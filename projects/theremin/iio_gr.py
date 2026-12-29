#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""iio_gr.py — libiio(ctypes) ↔ GNU Radio 桥接层（MLK Zynq-7020 + AD9361）

为什么需要这一层：本机 libiio 0.25 ↔ 板端 iiod 0.24 跨版本，gr-iio 的 FMComms 块在 tb.run() 段错误，
而 ctypes 调 libiio C-API 的 buffer_refill/push 实测稳定。所以 IQ 数据用 ctypes 搬运，之后的一切
滤波/变频/FFT/音频都交给 GNU Radio 标准块（见 theremin.py）。

内容：
  LibIio       最小 ctypes 封装（网络后端 ip:172.28.48.1:30431 → Windows portproxy → 板端 30431）
  IioRxSource  gr.sync_block：RX1(+RX2) 的 I/Q int16 → complex64 流（2.5 MS/s）
  TxCw         TX1(+TX2) 连续波：cyclic DMA 缓冲区单次 push，硬件无缝循环；stop() 先推全零再销毁
  TxWatchdog   独立看门狗线程：到时无条件停 TX（音频输出已迁往 audio_voice.AudioVoice）
"""
import ctypes
import os
import re
import socket
import subprocess
import sys
import threading
import time

import numpy as np
from gnuradio import gr

URI = b'ip:192.168.2.10:30431'
RX_DEV = b'cf-ad9361-lpc'
TX_DEV = b'cf-ad9361-dds-core-lpc'


def _tcp_ok(host, port=30431, timeout=0.8):
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def detect_uri(port=30431):
    """自动探测可达的板端 iiod 地址：优先直连 192.168.2.10，其次 WSL 默认网关，最后旧回退地址。"""
    cands = ['192.168.2.10']
    try:
        out = subprocess.run(['ip', 'route', 'show', 'default'], capture_output=True, text=True, timeout=3).stdout
        m = re.search(r'default via ([\d.]+)', out)
        if m and m.group(1) not in cands:
            cands.append(m.group(1))
    except Exception:
        pass
    if '172.28.48.1' not in cands:
        cands.append('172.28.48.1')
    for h in cands:
        if _tcp_ok(h, port):
            return 'ip:%s:%d' % (h, port)
    return 'ip:192.168.2.10:%d' % port


# --------------------------------------------------------------------------------------
# 板端 PHY 控制（串口，经 Windows python.exe interop 调用 board_ctl.py）
# --------------------------------------------------------------------------------------
def _win_exe(name):
    """在 WSL 里找 Windows 可执行文件路径；不在 WSL（直接跑在 Windows）时返回 None。"""
    if not os.path.exists('/proc/version') or 'microsoft' not in open('/proc/version').read().lower():
        return None
    try:
        p = subprocess.run(['bash', '-lc', 'command -v %s' % name], capture_output=True, text=True, timeout=10)
        path = p.stdout.strip().splitlines()[0] if p.stdout.strip() else ''
        return path or None
    except Exception:
        return None


def board_cmd(args, timeout=180, echo=True):
    """调用 Windows 侧 board_ctl.py。返回 (ok, 输出文本)。ok 取决于是否存在 ERR 行。"""
    here = os.path.dirname(os.path.abspath(__file__))
    win_py = _win_exe('python.exe')
    if win_py:
        here_w = subprocess.run(['wslpath', '-w', here], capture_output=True, text=True).stdout.strip()
        cmd = [win_py, here_w + '\\board_ctl.py'] + [str(a) for a in args]
    else:
        cmd = [sys.executable, os.path.join(here, 'board_ctl.py')] + [str(a) for a in args]
    try:
        p = subprocess.run(cmd, capture_output=True, timeout=timeout)
    except Exception as e:
        return False, 'board_ctl exec failed: %r' % (e,)
    out = (p.stdout or b'').decode('utf-8', 'replace').replace('\r', '')
    err = (p.stderr or b'').decode('utf-8', 'replace').replace('\r', '')
    txt = out + (('\n' + err) if err.strip() else '')
    if echo:
        for ln in txt.strip().splitlines():
            print('   [board] ' + ln, flush=True)
    return ('ERR' not in txt) and p.returncode == 0, txt


def board_values(txt):
    """把 board_ctl status 的 'OK key value' 行解析成 dict。"""
    d = {}
    for ln in txt.splitlines():
        parts = ln.split(None, 2)
        if len(parts) == 3 and parts[0] == 'OK':
            d[parts[1]] = parts[2]
    return d


# --------------------------------------------------------------------------------------
# ctypes libiio
# --------------------------------------------------------------------------------------
class LibIio:
    def __init__(self):
        lib = ctypes.CDLL('libiio.so.0')
        vp, sz, b = ctypes.c_void_p, ctypes.c_size_t, ctypes.c_bool
        lib.iio_create_context_from_uri.restype = vp
        lib.iio_create_context_from_uri.argtypes = [ctypes.c_char_p]
        lib.iio_context_set_timeout.argtypes = [vp, ctypes.c_uint]
        lib.iio_context_get_devices_count.restype = ctypes.c_uint
        lib.iio_context_get_devices_count.argtypes = [vp]
        lib.iio_context_get_device.restype = vp
        lib.iio_context_get_device.argtypes = [vp, ctypes.c_uint]
        lib.iio_device_get_name.restype = ctypes.c_char_p
        lib.iio_device_get_name.argtypes = [vp]
        lib.iio_device_get_channels_count.restype = ctypes.c_uint
        lib.iio_device_get_channels_count.argtypes = [vp]
        lib.iio_device_get_channel.restype = vp
        lib.iio_device_get_channel.argtypes = [vp, ctypes.c_uint]
        lib.iio_channel_get_id.restype = ctypes.c_char_p
        lib.iio_channel_get_id.argtypes = [vp]
        lib.iio_channel_is_output.restype = b
        lib.iio_channel_is_output.argtypes = [vp]
        lib.iio_channel_is_scan_element.restype = b
        lib.iio_channel_is_scan_element.argtypes = [vp]
        lib.iio_channel_enable.argtypes = [vp]
        lib.iio_device_create_buffer.restype = vp
        lib.iio_device_create_buffer.argtypes = [vp, sz, b]
        lib.iio_buffer_refill.restype = ctypes.c_ssize_t
        lib.iio_buffer_refill.argtypes = [vp, sz, sz]
        lib.iio_buffer_push.restype = ctypes.c_ssize_t
        lib.iio_buffer_push.argtypes = [vp]
        lib.iio_buffer_first.restype = vp
        lib.iio_buffer_first.argtypes = [vp, vp]
        lib.iio_buffer_step.restype = ctypes.c_ssize_t
        lib.iio_buffer_step.argtypes = [vp]
        lib.iio_buffer_destroy.argtypes = [vp]
        lib.iio_context_destroy.argtypes = [vp]
        self.lib = lib

    def open(self, uri=URI):
        if isinstance(uri, str):                      # argparse 给的是 str，ctypes 要 bytes
            uri = uri.encode()
        print('   [iio] 连接数据面 %s …' % uri.decode())   # 这一步要几秒，给用户一句进度
        ctx = self.lib.iio_create_context_from_uri(uri)
        if not ctx:
            raise RuntimeError('iio context %r failed (iiod/portproxy reachable?)' % uri)
        self.lib.iio_context_set_timeout(ctx, 10000)
        print('   [iio] 已连接')
        return ctx

    def find(self, ctx, name):
        lib = self.lib
        for i in range(lib.iio_context_get_devices_count(ctx)):
            d = lib.iio_context_get_device(ctx, i)
            if lib.iio_device_get_name(d) == name:
                return d
        raise RuntimeError('iio device %r not found' % name)


# --------------------------------------------------------------------------------------
# GNU Radio 源块：RX1 (+RX2)
# --------------------------------------------------------------------------------------
class IioRxSource(gr.sync_block):
    """RX I/Q → complex64。nch=2: 只开 RX1（输出 1 路）；nch=4: RX1+RX2（输出 2 路，样本对齐）。

    block=25000 样本/次（10 ms @ 2.5 MS/s，恰好是 F_OFF=1000 Hz 的 10 个整数周期：
    即使发生整块 DMA 丢样，相位跳变也是 2π·10k = 0，不会破坏相干解缠）。
    统计：self.stats = {'refills':n,'late':n,'max_ms':x,'sum_ms':x,'short':n}
    """

    def __init__(self, uri=URI, nch=2, block=25000, fs=2.5e6):
        gr.sync_block.__init__(self, name='IioRxSource', in_sig=[], out_sig=[np.complex64] * (nch // 2))
        self.nch, self.block, self.fs = nch, block, fs
        self.li = LibIio()
        self.ctx = self.li.open(uri)
        self.dev = self.li.find(self.ctx, RX_DEV)
        want = [b'voltage0', b'voltage1', b'voltage2', b'voltage3'][:nch]
        for i in range(self.li.lib.iio_device_get_channels_count(self.dev)):
            ch = self.li.lib.iio_device_get_channel(self.dev, i)
            if self.li.lib.iio_channel_get_id(ch) in want:
                self.li.lib.iio_channel_enable(ch)
        self.buf = self.li.lib.iio_device_create_buffer(self.dev, block, False)
        if not self.buf:
            raise RuntimeError('iio_device_create_buffer failed')
        ch0 = self.li.lib.iio_device_get_channel(self.dev, 0)
        self.ptr = self.li.lib.iio_buffer_first(self.buf, ch0)
        step = self.li.lib.iio_buffer_step(self.buf)
        if step != nch * 2:
            raise RuntimeError('unexpected buffer step %d (nch=%d)' % (step, nch))
        self.view = (ctypes.c_char * (block * nch * 2)).from_address(self.ptr)
        self.set_output_multiple(block)
        self.set_min_output_buffer(block * 2)
        self.stats = {'refills': 0, 'late': 0, 'max_ms': 0.0, 'sum_ms': 0.0, 'short': 0}
        self.lvl = [0.0, 0.0, 0.0, 0.0]         # [RX1_rms, RX1_peak, RX2_rms, RX2_peak]（满量程=1）
        self._running = True

    def work(self, input_items, output_items):
        if not self._running:
            return -1
        t0 = time.perf_counter()
        n = self.li.lib.iio_buffer_refill(self.buf, 0, self.block)
        dt = (time.perf_counter() - t0) * 1e3
        if n <= 0:
            print('[IioRxSource] refill returned %d -> stopping flowgraph' % n, flush=True)
            return -1
        st = self.stats
        st['refills'] += 1
        st['sum_ms'] += dt
        if dt > 2.0 * self.block / self.fs * 1e3:
            st['late'] += 1
        st['max_ms'] = max(st['max_ms'], dt)
        # 完整性校验：libiio 0.x refill 返回字节数（1.x 返回样本数，两者都认）。
        # 短读说明传输不完整，view 里可能残留上一块陈旧数据——宁可停流（上层报"数据流停止"）
        # 也不把陈旧样本当新数据送给跟踪器（那会让相位解缠跳整圈且事后无法从日志分辨）。
        want = self.block * self.nch * 2
        if n != want and n != self.block:
            st['short'] += 1
            print('[IioRxSource] refill short read (%d / %d bytes) -> stopping flowgraph' % (n, want), flush=True)
            return -1
        raw = np.frombuffer(self.view, dtype=np.int16).reshape(self.block, self.nch)
        k = 1.0 / 32768.0
        for o in range(self.nch // 2):
            out = output_items[o][:self.block]
            re = raw[:, 2 * o].astype(np.float32) * k
            im = raw[:, 2 * o + 1].astype(np.float32) * k
            out.view(np.float32)[0::2] = re
            out.view(np.float32)[1::2] = im
            self.lvl[2 * o] = float(np.sqrt(np.mean(re * re + im * im)))
            self.lvl[2 * o + 1] = float(max(float(np.abs(re).max()), float(np.abs(im).max())))
        return self.block

    def stop_stream(self):
        self._running = False

    def close(self):
        try:
            if getattr(self, 'buf', None):
                self.li.lib.iio_buffer_destroy(self.buf)
                self.buf = None
        except Exception:
            pass
        try:
            if getattr(self, 'ctx', None):
                self.li.lib.iio_context_destroy(self.ctx)
                self.ctx = None
        except Exception:
            pass


# --------------------------------------------------------------------------------------
# TX 连续波（cyclic DMA）
# --------------------------------------------------------------------------------------
class TxCw:
    """TX 连续波。波形 = A·exp(j·2π·f_off·n/fs)，n = fs/f_off 个样本恰好一个周期 → 硬件无缝循环。
    channels=(0,1) 只推 TX1；加 (2,3) 同时推 TX2（例如 TX2→电缆→RX2 做有线参考）。
    重要：libiio cyclic buffer 每个 buffer 只允许 push 一次，重复 push 会打死内核 TX DMA！
    因此 off() 直接销毁 buffer，on() 重新创建并单次 push。"""

    def __init__(self, uri=URI, fs=2.5e6, f_off=1000.0, amp=32000.0, channels=(0, 1), start=True):
        self.li = LibIio()
        self.lib = self.li.lib
        self.n = int(round(fs / f_off))
        self.channels = tuple(channels)
        self.four = self.channels == (0, 1, 2, 3)
        ids = [b'voltage0', b'voltage1', b'voltage2', b'voltage3'] if self.four else [b'voltage0', b'voltage1']
        self.ctx = self.li.open(uri)
        self.dev = self.li.find(self.ctx, TX_DEV)
        for i in range(self.lib.iio_device_get_channels_count(self.dev)):
            ch = self.lib.iio_device_get_channel(self.dev, i)
            # 只推 TX1 时沿用战役里验证过的 2 通道格式；TX2 也要时才开 4 通道
            if self.lib.iio_channel_get_id(ch) in ids:
                self.lib.iio_channel_enable(ch)
        self.raw = self._wave(fs, f_off, amp)
        self.buf = None
        self.emitting = False                     # 布尔：当前是否在辐射（方法 on()/off() 与它无关）
        self.alive = True
        self.expired = False
        self.t_on = 0.0
        self.t_off = 0.0
        self.lock = threading.RLock()
        if start:
            self.on()

    def _wave(self, fs, f_off, amp):
        n = np.arange(self.n)
        s = amp * np.exp(2j * np.pi * f_off * n / fs)
        raw = np.zeros((self.n, 4 if self.four else 2), np.int16)
        for c in self.channels:
            raw[:, c] = np.round(s.real if c % 2 == 0 else s.imag).astype(np.int16)
        return raw

    def _start_buf(self, raw):
        """创建全新 cyclic 缓冲区并仅 push 一次（避免对已 push 的 cyclic buffer 重复 push 打死 DMA）。"""
        with self.lock:
            if self.buf is not None:
                try:
                    self.lib.iio_buffer_destroy(self.buf)
                except Exception:
                    pass
                self.buf = None
            buf = self.lib.iio_device_create_buffer(self.dev, self.n, True)   # cyclic
            if not buf:
                raise RuntimeError('TX create_buffer failed')
            ptr = self.lib.iio_buffer_first(buf, self.lib.iio_device_get_channel(self.dev, 0))
            data = np.ascontiguousarray(raw)
            ctypes.memmove(ptr, data.tobytes(), data.nbytes)
            r = self.lib.iio_buffer_push(buf)
            if r < 0:
                try:
                    self.lib.iio_buffer_destroy(buf)
                except Exception:
                    pass
                raise RuntimeError('TX push failed (%d)' % r)
            self.buf = buf

    def off(self):
        """TX 静默：销毁 cyclic 缓冲区（board_ctl 已清零 8 个 DDS scale 寄存器，DAC 输出为真零）。"""
        with self.lock:
            if self.buf is not None:
                try:
                    self.lib.iio_buffer_destroy(self.buf)
                except Exception:
                    pass
                self.buf = None
            if self.emitting:
                self.emitting = False
                self.t_off = time.time()

    def on(self):
        """启动 TX：若当前未在发射，则新建 cyclic 缓冲区并单次 push。"""
        with self.lock:
            if self.emitting and self.buf is not None:
                return
            self._start_buf(self.raw)
            self.emitting = True
            self.t_on = time.time()
            self.expired = False

    def stop(self):
        self.off()
        self.alive = False
        with self.lock:
            if getattr(self, 'ctx', None):
                try:
                    self.lib.iio_context_destroy(self.ctx)
                except Exception:
                    pass
                self.ctx = None


class TxWatchdog(threading.Thread):
    """独立看门狗：到时或到点后无条件停 TX（即使主线程卡死）。"""

    def __init__(self, tx, seconds):
        threading.Thread.__init__(self, daemon=True)
        self.tx, self.t_end = tx, time.time() + seconds
        self.cancelled = False

    def cancel(self):
        """手动停止（T 键 / 收尾）时调用：立即退出且绝不置 expired。
        （历史 bug：cancel 只置 t_end=0，线程尾块照样执行，把手动停止误标成"到时"，
        配合 App.tx_tick 的 renew 逻辑会让 TX 在 3 s 后自动复发射。）"""
        self.cancelled = True
        self.t_end = 0.0

    def run(self):
        while time.time() < self.t_end:
            if not self.tx.emitting:                     # 注意：布尔叫 emitting（.on 是方法，改前撞名）
                return
            time.sleep(0.25)
        if self.cancelled or not self.tx.emitting:
            return
        print('\n[TxWatchdog] 到时 (%.0fs)，TX 置静' % (self.t_end - self.tx.t_on), flush=True)
        self.tx.off()
        self.tx.expired = True


