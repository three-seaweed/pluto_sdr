#!/usr/bin/env python3
# pa_probe.py — 探 PulseAudio 服务状态（-u 无缓冲，逐步打印）
import ctypes, sys, time
import numpy as np
print('step1 load lib', flush=True)
pa = ctypes.CDLL('libpulse-simple.so.0')
pa.pa_simple_new.restype = ctypes.c_void_p
pa.pa_simple_new.argtypes = [ctypes.c_char_p, ctypes.c_char_p, ctypes.c_int, ctypes.c_char_p, ctypes.c_char_p,
                             ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.POINTER(ctypes.c_int)]
pa.pa_simple_write.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_size_t, ctypes.POINTER(ctypes.c_int)]
pa.pa_simple_drain.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_int)]
class spec(ctypes.Structure):
    _fields_ = [('format', ctypes.c_int), ('rate', ctypes.c_uint32), ('channels', ctypes.c_uint8)]
class attr(ctypes.Structure):
    _fields_ = [(n, ctypes.c_uint32) for n in ('maxlength', 'tlength', 'prebuf', 'minreq', 'fragsize')]
U = ctypes.c_uint32(-1).value
err = ctypes.c_int(0)
rate = 48000
ss = spec(5, rate, 1)
at = attr(U, U, U, U, U)
print('step2 pa_simple_new …', flush=True)
t0 = time.time()
h = pa.pa_simple_new(None, b'pa-probe', 1, None, b'probe', ctypes.byref(ss), None, ctypes.byref(at), ctypes.byref(err))
print('step3 new -> h=%d err=%d  用时 %.2f s' % (h or 0, err.value, time.time() - t0), flush=True)
if h:
    t = np.arange(rate, dtype=np.float32)
    x = (0.3 * np.sin(2 * 3.14159265 * 440 * t / rate)).astype(np.float32)
    t0 = time.time()
    for i in range(0, rate, 4800):
        pa.pa_simple_write(h, x[i:i + 4800].ctypes.data_as(ctypes.c_void_p), 4800 * 4, ctypes.byref(err))
        time.sleep(0.1)
    t1 = time.time()
    rc = pa.pa_simple_drain(h, ctypes.byref(err))
    print('step4 实时供数1s 总用时 %.2f s  drain rc=%d 追用 %.2f s' % (t1 - t0, rc, time.time() - t1), flush=True)
    pa.pa_simple_free(h)
