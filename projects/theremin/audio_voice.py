#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""audio_voice.py — 独立时钟的音频线程（ctypes PulseAudio）

为什么要独立线程：雷达数据流的节拍由板子晶振决定，声卡节拍由电脑晶振决定，两者会漂移。
如果把音频塞（sink）直接挂在流图末尾限速，漂移要么让板端缓冲溢出（丢样）、要么让音频欠载。
这里改成"控制环 + 独立音频线程"：流图把 音高/音量/多普勒/状态 以 1 kS/s 写进一个环形缓冲，
音频线程按 48 kHz 自己的节拍去读——雷达侧慢了就沿用上一个值，快了就自动快进，互不拖累。

音频模式：
  theremin  f = 音高(Hz), g = 音量            —— 特雷门琴
  radar     f = 400 + 2·多普勒(Hz), g = 有目标  —— 多普勒"听音"：靠近音调升高，远离降低
"""
import ctypes
import math
import threading
import time
import wave

import numpy as np
from scipy import signal as sg

RATE = 48000


def pa_open(rate=RATE, latency_ms=40, name=b'sdr-theremin', device=None):
    """打开 PulseAudio 回放（pa_simple）。返回 (pa, handle)。失败抛 RuntimeError。"""
    pa = ctypes.CDLL('libpulse-simple.so.0')
    pa.pa_simple_new.restype = ctypes.c_void_p
    pa.pa_simple_new.argtypes = [ctypes.c_char_p, ctypes.c_char_p, ctypes.c_int, ctypes.c_char_p, ctypes.c_char_p,
                                 ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.POINTER(ctypes.c_int)]
    pa.pa_simple_write.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_size_t, ctypes.POINTER(ctypes.c_int)]
    pa.pa_simple_drain.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_int)]
    pa.pa_simple_free.argtypes = [ctypes.c_void_p]
    if hasattr(pa, 'pa_simple_get_latency'):
        pa.pa_simple_get_latency.restype = ctypes.c_uint64
        pa.pa_simple_get_latency.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_int)]

    class spec(ctypes.Structure):
        _fields_ = [('format', ctypes.c_int), ('rate', ctypes.c_uint32), ('channels', ctypes.c_uint8)]

    class attr(ctypes.Structure):
        _fields_ = [(n2, ctypes.c_uint32) for n2 in ('maxlength', 'tlength', 'prebuf', 'minreq', 'fragsize')]

    ss = spec(5, rate, 1)                        # PA_SAMPLE_FLOAT32LE = 5
    # 全部 -1 = 用 PulseAudio 默认（实测 WSLg 下真在实时播放）。
    # 注意 prebuf 不能设巨大值：PA 会攒不满缓冲而永远不开始播（症状=无声、延迟涨到几分钟）
    at = attr(ctypes.c_uint32(-1).value, ctypes.c_uint32(-1).value,
              ctypes.c_uint32(-1).value, ctypes.c_uint32(-1).value, ctypes.c_uint32(-1).value)
    err = ctypes.c_int(0)
    h = pa.pa_simple_new(None, name, 1, device, name, ctypes.byref(ss), None, ctypes.byref(at), ctypes.byref(err))
    if not h:
        raise RuntimeError('pa_simple_new failed (err=%d) — WSLg 音频服务不可用?' % err.value)
    return pa, h


class AudioVoice(threading.Thread):
    """控制环（fs_ctrl）→ 合成 → PulseAudio / WAV。线程安全的入口只有 write() 和几个 set_*()。"""

    def __init__(self, fs_ctrl=1000.0, latency_ms=25.0, vol=0.6, mode='theremin', wav=None, audio=True,
                 device=None, chunk_ms=5.0):
        threading.Thread.__init__(self, daemon=True)
        self.fs_ctrl = float(fs_ctrl)
        self.ratio = self.fs_ctrl / RATE
        self.cap = 1 << 16
        self.buf = np.zeros((4, self.cap), np.float32)   # 行：f, g, fd, st
        self.head = 0                                    # 已写入的控制样本数（单调递增）
        self.lock = threading.Lock()
        self.m = 0                                       # 已合成的音频样本数
        self.off = 0                                     # 读指针偏移（自适应超前量用）
        self.ahead = max(4, int(latency_ms * self.fs_ctrl / 1000.0))
        self.chunk = int(chunk_ms * RATE / 1000.0)
        self.vol = vol
        self.mode = mode
        self.mute = False
        self.ph = 0.0
        self.gz = np.zeros(1)
        self.fz = np.zeros(1)
        self.ga = math.exp(-1.0 / (0.006 * RATE))        # 音量平滑 6 ms（防拉链噪声）
        self.fa = math.exp(-1.0 / (0.002 * RATE))        # 频率平滑 2 ms
        self.lat_ms = 0.0                                # 单位：毫秒 (ms)
        self.n_starved = 0                               # 控制环空转计数（雷达侧供数不及）
        self._run = True
        self.pa = None
        if audio:
            last = None
            for k in range(3):                     # 音频服务可能刚启动没就绪：重试 3 次
                try:
                    self.pa, self.h = pa_open(RATE, 40, device=device)
                    break
                except RuntimeError as e:
                    last = e
                    print('   音频第 %d 次打开失败（%r），%d s 后重试…' % (k + 1, e, 3), flush=True)
                    time.sleep(3)
            else:
                raise RuntimeError('重试 3 次仍失败：%r' % (last,))
            self.err = ctypes.c_int(0)
        self.wav = wave.open(wav, 'wb') if wav else None
        if self.wav:
            self.wav.setnchannels(1)
            self.wav.setsampwidth(2)
            self.wav.setframerate(RATE)
        self.start()

    # ---------------- 流图线程调用 ----------------
    def write(self, f, g, fd=None, st=None):
        n = len(f)
        if n == 0:
            return
        pos = (np.arange(self.head, self.head + n) % self.cap)
        with self.lock:
            self.buf[0, pos] = f
            self.buf[1, pos] = g
            if fd is not None:
                self.buf[2, pos] = fd
            if st is not None:
                self.buf[3, pos] = st
            self.head += n

    # ---------------- 控制接口 ----------------
    def set_vol(self, v):
        self.vol = max(0.0, min(1.5, v))

    def set_mute(self, m):
        self.mute = bool(m)

    def set_mode(self, mode):
        self.mode = mode

    def close(self):
        self._run = False
        self.join(timeout=3.0)
        if self.wav:
            self.wav.close()
            self.wav = None
        if self.pa:
            try:
                self.pa.pa_simple_drain(self.h, ctypes.byref(self.err))
                self.pa.pa_simple_free(self.h)
            except Exception:
                pass
            self.pa = None

    # ---------------- 线程体 ----------------
    def run(self):
        t0 = None
        while self._run:
            c0 = int(self.m * self.ratio) + self.off
            with self.lock:
                # 自适应超前量：希望控制环里总有约 ahead 个样本"在路上"；积压太多就快进（降低延迟）
                lead = self.head - (c0 + int(self.chunk * self.ratio))
                if lead > 3 * self.ahead:
                    self.off += lead - self.ahead
                    c0 = int(self.m * self.ratio) + self.off
                idx = (np.arange(self.chunk) * self.ratio).astype(np.int64) + c0
                if self.head == 0:
                    data = np.zeros((4, self.chunk), np.float32)
                else:
                    have = idx < self.head
                    if not have.all():
                        self.n_starved += 1
                    idx = np.clip(idx, 0, self.head - 1)
                    data = self.buf[:, idx % self.cap]
            f, g, fd, st = data
            if self.mode == 'radar':
                f = 400.0 + 2.0 * fd
                g = 0.55 * st
            g = g * (0.0 if self.mute else 1.0)
            gs, self.gz = sg.lfilter([1.0 - self.ga], [1.0, -self.ga], g, zi=self.gz)
            fs_, self.fz = sg.lfilter([1.0 - self.fa], [1.0, -self.fa], f, zi=self.fz)
            ph = self.ph + 2 * np.pi * np.cumsum(fs_) / RATE
            self.ph = float(ph[-1] % (2 * np.pi))
            out = np.sin(ph) * gs * self.vol
            np.clip(out, -0.98, 0.98, out=out)
            self.m += self.chunk
            # 墙钟 pacing：maxlength 无限时 pa_simple_write 永不阻塞，线程全速排队会让声音越落越远。
            # 第 self.m 个音频样本的“应有时刻”是 t0 + m/RATE，早于它就睡——保证供数不快于实时。
            if t0 is None:
                t0 = time.time()
            ahead = t0 + self.m / RATE - time.time()
            if ahead > 0.005:
                time.sleep(min(ahead, 0.3))
            if self.wav:
                self.wav.writeframes((out * 32767).astype('<i2').tobytes())
            if self.pa:
                x = np.ascontiguousarray(out, dtype=np.float32)
                r = self.pa.pa_simple_write(self.h, x.ctypes.data_as(ctypes.c_void_p), x.nbytes,
                                            ctypes.byref(self.err))
                if r < 0:
                    return
                if hasattr(self.pa, 'pa_simple_get_latency'):
                    self.lat_ms = self.pa.pa_simple_get_latency(self.h, ctypes.byref(self.err)) / 1000.0
