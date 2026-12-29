#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""theremin.py — SDR 特雷门琴 / CW 多普勒雷达 主程序（GNU Radio 3.10 + 自定义块）

原理（单载波连续波 CW 雷达 + 相干参考）：
    TX1 发单音 f_c；手把一部分能量反射回 RX1。RX2 接同一发射信号做"相干参考"，
    q[n] = RX1[n] / RX2[n] —— 收发两个本振的相对相位噪声在比值里逐样本抵消，只剩
        q = C(直漏+静态杂波) + E(手回波)，  E 的相位 φ = -2π·L/λ，L = TX→手 + 手→RX 的路径长
    手沿视线每移动 λ/2 (2.477GHz 时 6.06 cm) 相位转一整圈 → 距离；相位的导数 → 多普勒 → 速度。

运行模式（在 WSL Ubuntu 里执行；Windows 下可双击 run_theremin.bat）：
    python3 theremin.py play      板卡实机：特雷门琴（需要 RX2 接参考天线）——默认模式
    python3 theremin.py radar     板卡实机：多普勒"听音"（靠近音调升高/远离降低），看多普勒谱
    python3 theremin.py sim       无板卡仿真：射频级两通道仿真 → 真实前端链 → 跟踪器 → 声音
    python3 theremin.py replay --replay logs/xxx/q.cf32    回放录音重新处理
    python3 theremin.py survey    板卡 RX-only 频点占用扫描（不发射）
    python3 theremin.py status / txoff                          查状态 / TX 置静

常用参数：
    --freq 2477e6 --rxgain 40 --txgain -30     频率 / 接收增益 / 发射衰减（准则 R4：≤ -25 dB）
    --cap 60 --renew 1 --gap 3 --total 1800    单次辐射上限 s / 到时自动续开 / 间隔 s / 会话总时长上限 s
    --scale free|major|chromatic|pentatonic    音阶（运行中按 M 切换）
    --ref wireless|wired|none                  RX2 参考来自天线 / TX2→衰减器→RX2 电缆 / 不用 RX2
    --no-gui --no-audio --fast --duration N    无界面自检 / 仿真不限速
按键：C 校准  X 清除校准  R 重学背景  M 音阶  A 锚定距离  ←→每半音厘米数  ↑↓移调  S 静音  V 音量
      T 停止发射  Y 重新开启发射  Q/Esc 退出
"""
import argparse
import csv
import datetime
import math
import os
import re
import sys
import threading
import time

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
try:
    import gnuradio                                     # noqa: F401  先探一下环境
except ImportError:
    sys.exit('当前 Python 没装 GNU Radio —— 你多半在 conda base 环境里（提示符带 (base）。\n'
             '  解决：执行 conda deactivate 直到提示符没有 (base)；\n'
             '  或直接用系统解释器：/usr/bin/python3 theremin.py …')
import theremin_blocks as tb          # noqa: E402
import iio_gr                         # noqa: E402
from audio_voice import AudioVoice    # noqa: E402
from gnuradio import gr, blocks, filter              # noqa: E402
from scipy import signal as sg      # noqa: E402

FS_RF = 2.5e6
F_OFF = 1000.0                         # 发射单音相对本振的频偏（基带 +1 kHz）
FS_NB = 1000.0                         # 窄带采样率
TX_MIN = -25.0                         # 2.4 GHz 准则 R4：hardwaregain ≤ -25 dB
TX_MIN_433 = -35.0                     # 433.05-434.79 MHz 受控微功率：hardwaregain ≤ -35 dB


def _tx_limit_for_freq(freq_hz):
    if 2400e6 <= freq_hz <= 2483.5e6:
        return TX_MIN
    if 433.05e6 <= freq_hz <= 434.79e6:
        return TX_MIN_433
    return None


# ======================================================================================
# 数据分发：跟踪器输出 → 音频线程 / GUI 环 / 日志
# ======================================================================================
class View(object):
    """GUI 环形缓冲（流图线程写，Qt 定时器读）。"""

    def __init__(self, n=20000, ne=12288):
        self.lock = threading.Lock()
        self.n = n
        self.x = np.full(n, np.nan)
        self.v = np.zeros(n)
        self.fd = np.zeros(n)
        self.st = np.zeros(n)
        self.a = np.zeros(n)
        self.e = np.zeros(ne, np.complex64)
        self.fill = 0                                   # 环里有效样本数（≤ n）

    def push(self, e, x, v, a, fd, st):
        k = min(len(x), self.n)
        if k < len(x):
            e, x, v, a, fd, st = e[-k:], x[-k:], v[-k:], a[-k:], fd[-k:], st[-k:]
        with self.lock:
            for arr, src in ((self.x, x), (self.v, v), (self.fd, fd), (self.st, st), (self.a, a)):
                arr[:-k] = arr[k:]
                arr[-k:] = src
            self.fill = min(self.n, self.fill + k)
            ke = min(k, len(self.e))
            self.e[:-ke] = self.e[ke:]
            self.e[-ke:] = e[-ke:]

    def snap(self):
        with self.lock:
            return tuple(np.copy(z) for z in (self.x, self.v, self.fd, self.st, self.a, self.e))

    def e_win(self, m):
        """最近 m 个残差样本（complex64）及其中有效个数。"""
        with self.lock:
            return self.e[len(self.e) - m:].copy(), min(self.fill, m)

    def win(self, npts, step):
        """最近 npts×step 个样本、每 step 抽一点（最旧在前，最新在后）；还没填到的点为 NaN。"""
        m = npts * step
        with self.lock:
            fill = min(self.fill, m)
            res = [arr[len(arr) - m:][m - 1::-step][::-1].copy() for arr in (self.x, self.v, self.fd, self.st, self.a)]
        nv = (fill - 1) // step + 1 if fill > 0 else 0
        for arr in res:
            arr[:npts - nv] = np.nan
        return res


class NarrowProc(gr.sync_block):
    """跟踪 + 输出（全流图唯一的 Python 块，1 kS/s）。

    输入：两路 1 kS/s（RX1、RX2——已由 GNU Radio 自带的 C++ 块搬到基带、低通、抽取）→ q = RX1/RX2；
          或单路（回放的 q，或 --ref none 时 RX1 自参考）。
    为什么 Python 块只留这一个、而且每次处理 ≥10 ms：GNU Radio 给每个块各开一个线程，Python 块每次被
    调用都要先拿 GIL、再给每个端口现包一个 numpy 数组（gnuradio/gr/gateway.py 的 handle_general_work）。
    块多、每次只处理几个样本时，这些固定开销远大于计算本身——实测 5 个 Python 块时整条链只有 0.35 倍实时，
    合并后 1.00 倍。

    输出端口：0 q(c)  1 e(c)  2 x  3 v  4 |e|  5 fd  6 st  7 pitch  8 gain"""

    def __init__(self, app, n_in=2, self_ref=False, chunk_ms=10):
        gr.sync_block.__init__(self, name='NarrowProc', in_sig=[np.complex64] * n_in,
                               out_sig=[np.complex64, np.complex64] + [np.float32] * 7)
        self.set_output_multiple(max(1, int(chunk_ms)))
        self.app = app
        self.core = tb.EchoTrackerCore(app.p)
        self.self_ref = tb.SelfReference(FS_NB, 0.4) if self_ref else None
        self.bmag = 0.0
        self.q_hold = 0j
        self.calls = 0

    def work(self, input_items, output_items):
        n = len(output_items[0])
        if n <= 0:
            return 0
        if len(input_items) >= 2:
            b = input_items[1][:n]
            bm = float(np.median(np.abs(b)))
            self.bmag = 0.99 * self.bmag + 0.01 * bm if self.bmag > 0 else bm
            bad = np.abs(b) < 0.2 * self.bmag                 # 参考通道瞬时为零附近：除法会炸，保持上一拍
            q = np.where(bad, self.q_hold, input_items[0][:n] / np.where(bad, 1.0, b))
            self.q_hold = q[-1]
        elif self.self_ref is not None:
            q = self.self_ref.run(input_items[0][:n])
        else:
            q = input_items[0][:n]
        q = q.astype(np.complex64)
        o = self.core.process(q)
        output_items[0][:n] = q
        output_items[1][:n] = o['e']
        for k, key in enumerate(('x', 'v', 'a', 'fd', 'st', 'pitch', 'gain')):
            output_items[2 + k][:n] = np.nan_to_num(o[key], copy=False).astype(np.float32, copy=False)
        self.calls += 1
        self.app.push(o['e'], o['x'], o['v'], o['a'], o['fd'], o['st'], o['pitch'], o['gain'])
        return n


# ======================================================================================
# 射频级仿真源：两通道 2.5 MS/s（收发本振相对相位随机游走、直漏、手回波、躯干回波、噪声、12 bit 量化）
# ======================================================================================
class SimRf(gr.sync_block):
    T_ENTER, T_ARR, T_HOLD_END, T_CAL = 2.8, 3.3, 5.0, 3.5

    def __init__(self, p, motion, snr_db=30.0, body_cm=60.0, body_rel=0.4, pn=0.002, seed=7, truth=None,
                 realtime=True, rx2_step_db=0.0):
        """realtime=True：按墙钟自己节拍（GNU Radio 的 throttle 块在 WSL 里睡过头，实测只有 0.43 倍实时），
        并用小块（4096 点 = 1.6 ms）产出以降低延迟；False：不限速、大块。
        rx2_step_db>0：给 RX2 参考通道注入每 2 s 一档的增益台阶（模拟 AGC 跳变）——相干比值的
        结构性优势在仿真里恒成立，参考通道的独立损伤只有显式注入才变成可测维度。"""
        gr.sync_block.__init__(self, name='SimRf', in_sig=[], out_sig=[np.complex64, np.complex64])
        self.p = p
        self.fs = FS_RF
        self.realtime = realtime
        self.N = 16384                                    # 与实板 IioRxSource 相同：6.55 ms 一块
        self.t0 = None
        # 随机数池：运行时每信号秒要用 1250 万个高斯数，逐块现生成会占掉半个 CPU（实测 0.5 s/信号秒）。
        # 这里一次性生成 float32 池，运行时只切片。相位随机游走按指针顺序取（保证连续），噪声每块随机取一段。
        self.pool = np.random.default_rng(seed + 99).standard_normal(1 << 23, dtype=np.float32)
        self.pp = 0
        self.plen = len(self.pool)
        self.tone_period = int(round(FS_RF / F_OFF))
        self.tone = np.exp(2j * np.pi * F_OFF * np.arange(self.tone_period) / FS_RF).astype(np.complex64)
        self.step = 128                              # 距离每 51 µs 更新一次（手 2 m/s 时误差 < λ/1000）
        self.set_output_multiple(self.N)
        self.rng = np.random.default_rng(seed)
        self.pn = pn
        self.rx2_step_db = rx2_step_db
        self.sc = tb.SimScene(p, motion=motion, enter_s=0.0, cal_s=0.0, seed=seed)   # 只用它的 d_of_t
        self.pyb_keep = [self.sc]
        self.psi = 0.0
        self.n = 0
        self.h2 = (0.5 * p.ant_sep_cm) ** 2
        self.l0 = p.path_l2(p.x_cal_cm)
        self.c1 = np.complex64(0.12 * np.exp(0.7j))      # TX→RX1 直漏（-18 dBFS）
        self.c2 = np.complex64(0.03 * np.exp(-1.2j))     # TX→RX2 参考耦合（-30 dBFS）
        self.e2 = np.complex64(np.exp(0.9j))
        self.b2p = np.complex64(np.exp(-0.5j))
        self.a1 = 0.127 * abs(self.c1)             # 3 cm 处手回波 / 直漏 = 0.127
        self.k2, self.b2 = 0.15, 0.4               # 手 / 躯干回波进入 RX2 的比例
        self.sigma = self.a1 * (self.l0 / p.path_l2(45.0)) ** 2 * 10 ** (-snr_db / 20)
        self.b1 = body_rel * self.a1 * (self.l0 / p.path_l2(body_cm)) ** 2
        self.d_now = float('nan')
        self.truth = open(truth, 'w', newline='') if truth else None
        if self.truth:
            self.tw = csv.writer(self.truth)
            self.tw.writerow(['t', 'd_cm'])

    def _pool_seq(self, n):
        """从随机数池顺序取 n 个（环绕时拼两段）——相位噪声的增量必须连续。"""
        a = self.pp % self.plen
        out = self.pool[a:a + n]
        if len(out) < n:
            out = np.concatenate([out, self.pool[:n - len(out)]])
        self.pp = a + n
        return out

    @staticmethod
    def _expand(k, step, grid):
        """粗网格值(每 step 个样本一点，首点对齐块起点) → 逐样本线性插值，float32。"""
        return np.interp(k, np.arange(0, (len(grid) - 1) * step + 1, step), grid).astype(np.float32)

    def _noise(self, n):
        a = int(self.rng.integers(0, self.plen - 2 * n))
        return self.sigma * (self.pool[a:a + n] + 1j * self.pool[a + n:a + 2 * n])

    def d_of_t(self, t):
        p = self.p
        if t < self.T_ENTER:
            return float('nan')
        if t < self.T_ARR:
            return 60.0 + (p.x_cal_cm - 60.0) * tb._minjerk((t - self.T_ENTER) / (self.T_ARR - self.T_ENTER))
        if t < self.T_HOLD_END:
            return p.x_cal_cm
        return self.sc.d_of_t(t - self.T_HOLD_END)

    def work(self, input_items, output_items):
        n = self.N
        p = self.p
        n0 = self.n
        if self.realtime:
            if self.t0 is None:
                self.t0 = time.time()
            while True:                                  # 这一块的最后样本时刻将至才产出（最多早 2 ms）
                ahead = self.t0 + (n0 + n) / self.fs - time.time()
                if ahead <= 0.002:
                    break
                time.sleep(min(ahead - 0.001, 0.05))
        self.n += n
        # 注意：本机 numpy 的 float64 超越函数(cos/exp)比 float32 慢 25 倍、complex128 的 clip 慢 7 倍，
        # 所以这里全程用 float32 / complex64。粗网格上的少量 float64 运算无所谓。
        k = np.arange(n)
        # ---- 收发本振相对相位噪声：前向随机游走，每 16 个样本一步，中间线性插值 ----
        kg = np.arange(0, n + 16, 16)
        inc = self._pool_seq(len(kg))
        if self.pn > 0.0:
            pg = (self.psi + self.pn * np.concatenate(([0.0], np.cumsum(inc[:-1], dtype=np.float64)))).astype(np.float32)
            self.psi = float(pg[-1] + self.pn * inc[-1])
            s = self._expand(k, 16, np.cos(pg)) + 1j * self._expand(k, 16, np.sin(pg))
            s *= self.tone[(n0 + k) % self.tone_period]
        else:
            s = self.tone[(n0 + k) % self.tone_period].copy()
        # ---- 手 / 躯干回波包络：每 step 个样本更新一次，逐样本线性插值（相位对距离极敏感，不能零阶保持）----
        step = self.step
        gk = np.arange(0, n + step, step)
        dg = np.array([self.d_of_t((n0 + g) / self.fs) for g in gk])
        l2 = np.sqrt(np.nan_to_num(dg, nan=1e9) ** 2 + self.h2)
        ph = self._expand(k, step, -4 * np.pi * l2 / (100.0 * p.lam))
        E1 = self._expand(k, step, self.a1 * (self.l0 / l2) ** 2) * (np.cos(ph) + 1j * np.sin(ph))
        B = self.b1 * np.exp(1j * (0.6 * np.sin(2 * np.pi * 0.25 * (n0 + gk) / self.fs) - 2.1).astype(np.float32))
        B = np.repeat(B, step)[:n]
        E2 = self.k2 * E1 * self.e2
        r1 = (self.c1 + E1 + B) * s + self._noise(n)
        g2 = 1.0
        if self.rx2_step_db:                             # RX2 独立损伤：增益台阶作用在信号+噪声上（AGC 在 ADC 前）
            seg = int((n0 + n / 2) / (2.0 * self.fs)) % 2
            g2 = 10.0 ** (self.rx2_step_db / 20.0 * seg)
        r2 = ((self.c2 + E2 + self.b2 * B * self.b2p) * s + self._noise(n)) * g2
        for r, o in ((r1, output_items[0]), (r2, output_items[1])):
            o[:n] = np.round(r * 2048.0) * np.float32(1.0 / 2048.0)          # 12 bit 量化（幅度远小于满量程，无需限幅）
        self.d_now = self.d_of_t((n0 + n - 1) / self.fs)
        if self.truth:                               # 真值每 100 Hz 记一行
            kk = ((n0 + 24999) // 25000) * 25000
            while kk < n0 + n:
                self.tw.writerow(['%.2f' % (kk / self.fs), '%.4f' % self.d_of_t(kk / self.fs)])
                kk += 25000
        return n

    def close(self):
        if self.truth:
            self.truth.close()
            self.truth = None


class PacedSource(gr.sync_block):
    """回放源：complex64 文件 → 流。realtime=True 按墙钟自节拍（块 20 ms），False 不限速。"""

    def __init__(self, path, rate, realtime=True):
        gr.sync_block.__init__(self, name='PacedSource', in_sig=[], out_sig=[np.complex64])
        self.data = np.fromfile(path, dtype=np.complex64)
        if len(self.data) == 0:
            raise RuntimeError('回放文件为空: %s' % path)
        self.k = 0
        self.rate = float(rate)
        self.realtime = realtime
        # 快进也用小块：回放里的事件（如校准）只能在 push 的分块边界触发，块太大事件就会晚到几秒
        self.N = 20 if realtime else 200
        self.t0 = None

    def work(self, input_items, output_items):
        if self.k >= len(self.data):
            return -1                                   # 文件读完，流图正常结束
        n = min(self.N, len(self.data) - self.k, len(output_items[0]))
        if self.realtime:
            if self.t0 is None:
                self.t0 = time.time()
            while True:
                ahead = self.t0 + (self.k + n) / self.rate - time.time()
                if ahead <= 0.002:
                    break
                time.sleep(min(ahead - 0.001, 0.05))
        output_items[0][:n] = self.data[self.k:self.k + n]
        self.k += n
        return n


# ======================================================================================
# GUI
# ======================================================================================
try:
    from PyQt5 import Qt, QtCore, QtGui
    try:
        from PyQt5 import sip
    except ImportError:
        import sip
    HAS_QT = True
except Exception:                                      # pragma: no cover
    HAS_QT = False

COL_BG, COL_FG, COL_DIM, COL_ACC, COL_WARN, COL_BAD = '#101418', '#e6edf3', '#8b949e', '#3fb950', '#d29922', '#f85149'


def _mk_readout():
    class ReadoutW(Qt.QWidget):
        """大号读数 + 音阶标尺。"""

        def __init__(self, app):
            Qt.QWidget.__init__(self)
            self.app = app
            self.setMinimumHeight(228)

        def paintEvent(self, ev):
            p = QtGui.QPainter(self)
            p.fillRect(self.rect(), QtGui.QColor(COL_BG))
            p.setRenderHint(QtGui.QPainter.Antialiasing)
            app, c, pr = self.app, self.app.core, self.app.p
            x, v, fd, st = app.cur
            w, h = self.width(), self.height()
            ruler_top = h - 64
            located = st > 0.5 and np.isfinite(x)
            pending = st > 0.5 and c.re_pending
            # ---- 状态徽标 ----
            if not c.warm_done:
                st_txt, st_col = '学习空房间背景中·请拿开手', COL_WARN
            elif st > 0.5 and not pending:
                st_txt, st_col = ('已定位' if c.cal is not None else '相对模式'), COL_ACC
            elif pending:
                st_txt, st_col = '有回波·等待停稳定位', COL_WARN
            else:
                st_txt, st_col = '无手', COL_DIM
            p.setPen(QtGui.QColor(st_col))
            p.setFont(Qt.QFont('Sans', 11))
            p.drawText(QtCore.QRect(w - 300, 6, 290, 22), int(Qt.Qt.AlignRight | Qt.Qt.AlignVCenter), st_txt)
            # ---- 音名 / 频率 ----
            if located and not pending and c.note_cur is not None:
                if pr.scale == 'free':
                    name, f_hz = '~' + tb.note_name(c.note_cur), float(tb.midi_to_hz(c.note_cur))
                    col = COL_FG
                else:
                    name, f_hz = tb.note_name(c.note_cur), float(tb.midi_to_hz(c.note_cur))
                    col = COL_ACC
                f_txt = '%.1f Hz' % f_hz
            else:
                name, f_txt, col = '--', '', COL_DIM
            p.setPen(QtGui.QColor(col))
            p.setFont(Qt.QFont('Sans', 34, Qt.QFont.Bold))
            p.drawText(QtCore.QRect(14, 2, 300, 56), int(Qt.Qt.AlignLeft | Qt.Qt.AlignVCenter), name)
            p.setFont(Qt.QFont('Sans', 15))
            p.drawText(QtCore.QRect(220, 14, 240, 30), int(Qt.Qt.AlignLeft | Qt.Qt.AlignVCenter), f_txt)
            # ---- 距离 / 速度 / 多普勒 ----
            p.setFont(Qt.QFont('Sans', 12))
            rows = [
                ('距离', ('%.2f cm' % x) if located and not pending else '--', COL_FG),
                ('速度', ('%+.1f cm/s %s' % (v, '靠近' if v > 0.5 else ('远离' if v < -0.5 else ''))) if located else '--', COL_FG),
                ('多普勒', ('%+.2f Hz' % fd) if located else '--', COL_FG),
            ]
            for i, (k, val, col) in enumerate(rows):
                yy = 58 + i * 22
                p.setPen(QtGui.QColor(COL_DIM))
                p.drawText(QtCore.QRect(16, yy, 70, 22), int(Qt.Qt.AlignLeft | Qt.Qt.AlignVCenter), k)
                p.setPen(QtGui.QColor(col))
                p.drawText(QtCore.QRect(90, yy, 260, 22), int(Qt.Qt.AlignLeft | Qt.Qt.AlignVCenter), val)
            # ---- 校准 / 幅度信息 ----
            p.setPen(QtGui.QColor(COL_DIM))
            p.setFont(Qt.QFont('Sans', 10))
            info = '%s | %s | 校准: %s | |e| %.4g  门限 %.4g' % (
                ('近场 γ=%.2f' % pr.nf_gamma) if pr.track_mode == 'nearfield' else '相位雷达',
                app.p.scale, ('有' if c.cal is not None else '无'), c.a_sm, c.thr_lo if np.isfinite(c.thr_lo) else 0.0)
            p.drawText(QtCore.QRect(370, 62, w - 380, 22), int(Qt.Qt.AlignLeft | Qt.Qt.AlignVCenter), info)
            p.setPen(QtGui.QColor(COL_WARN if app.last_event else COL_DIM))
            p.drawText(QtCore.QRect(370, 86, w - 380, 36), int(Qt.Qt.AlignLeft | Qt.Qt.AlignTop), app.last_event)
            # ---- 回波/门限 条（对准辅助）：≥1 才会检出；<3 说明回波偏弱 → 手再近些 / 天线正对手 / 让开金属物 ----
            thr = c.thr_lo
            r = (c.a_sm / thr) if (np.isfinite(thr) and thr > 0) else float('nan')
            bx0, bx1, by = 370.0, float(w - 16), 136
            lg0, lg1 = math.log10(0.3), math.log10(30.0)
            p.setPen(QtGui.QColor(COL_DIM))
            p.setFont(Qt.QFont('Sans', 10))
            p.drawText(QtCore.QRect(16, by - 9, 340, 18), int(Qt.Qt.AlignRight | Qt.Qt.AlignVCenter),
                       '回波 / 门限  %s' % ('--' if not np.isfinite(r) else '×%.1f' % r))
            p.drawRect(QtCore.QRectF(bx0, by - 6, bx1 - bx0, 12))
            if np.isfinite(r):
                f = min(1.0, max(0.0, (math.log10(max(r, 1e-3)) - lg0) / (lg1 - lg0)))
                col = COL_ACC if r >= 3.0 else (COL_WARN if r >= 1.0 else COL_BAD)
                p.fillRect(QtCore.QRectF(bx0, by - 6, f * (bx1 - bx0), 12), QtGui.QColor(col))
                for rr in (1.0, 3.0, 10.0):
                    xx = bx0 + (math.log10(rr) - lg0) / (lg1 - lg0) * (bx1 - bx0)
                    p.setPen(QtGui.QColor('#30363d'))
                    p.drawLine(QtCore.QPointF(xx, by - 6), QtCore.QPointF(xx, by + 6))
            # ---- 标尺 ----
            x0, x1 = pr.x_cal_cm, max(pr.fade2_cm, pr.x_cal_cm + 10.0)
            px0, px1 = 16.0, float(w - 16)
            sx = lambda d: px0 + (d - x0) / (x1 - x0) * (px1 - px0)    # noqa: E731
            p.setPen(QtGui.QColor(COL_DIM))
            p.drawLine(QtCore.QPointF(px0, ruler_top + 30), QtCore.QPointF(px1, ruler_top + 30))
            sc = tb.SCALES[pr.scale]
            semis = range(pr.base_note - 60, pr.base_note + 12)
            for k in semis:
                if sc is not None and (k % 12) not in sc:
                    continue
                d = pr.x_cal_cm + (pr.base_note - k) * pr.cm_per_semitone
                if d < x0 - 1e-6 or d > x1 + 1e-6:
                    continue
                xp = sx(d)
                major = (k % 12) == 0
                p.setPen(QtGui.QColor(COL_FG if major else COL_DIM))
                p.drawLine(QtCore.QPointF(xp, ruler_top + 30 - (14 if major else 7)), QtCore.QPointF(xp, ruler_top + 30))
                if major or (pr.cm_per_semitone >= 2.0 and (sc is None or (k % 12) in sc)):
                    p.setFont(Qt.QFont('Sans', 9))
                    p.drawText(QtCore.QRect(int(xp) - 20, ruler_top + 34, 40, 18), int(Qt.Qt.AlignHCenter | Qt.Qt.AlignVCenter),
                               tb.note_name(k))
            fade = pr.fade1_cm
            if pr.fade2_cm > fade:
                p.setPen(QtGui.QColor('#30363d'))
                for xx in range(int(sx(fade)), int(sx(pr.fade2_cm)), 6):
                    p.drawLine(QtCore.QPointF(xx, ruler_top + 28), QtCore.QPointF(xx, ruler_top + 32))
            if not c.warm_done:
                p.setPen(QtGui.QColor(COL_WARN))
                p.setFont(Qt.QFont('Sans', 10))
                p.drawText(QtCore.QRect(int(px0), ruler_top - 2, int(px1 - px0), 18), int(Qt.Qt.AlignHCenter | Qt.Qt.AlignVCenter),
                           '正在学习背景（约 1.5 秒），请先让手离开天线…')
            elif located and not pending:
                xp = min(max(sx(x), px0), px1)
                col = COL_ACC if c.cal is not None else COL_WARN
                p.setPen(QtGui.QColor(col))
                p.setBrush(QtGui.QColor(col))
                pts = [QtCore.QPointF(xp, ruler_top + 12), QtCore.QPointF(xp - 9, ruler_top - 2), QtCore.QPointF(xp + 9, ruler_top - 2)]
                poly = QtGui.QPolygonF(pts)
                p.drawPolygon(poly)
            elif pending:
                p.setPen(QtGui.QColor(COL_WARN))
                p.setFont(Qt.QFont('Sans', 10))
                p.drawText(QtCore.QRect(int(px0), ruler_top - 2, int(px1 - px0), 18), int(Qt.Qt.AlignHCenter | Qt.Qt.AlignVCenter),
                           '手停稳 0.25 秒即可定位（或把手凑近天线 5 cm 内）')
            p.setPen(QtGui.QColor(COL_DIM))
            p.setFont(Qt.QFont('Sans', 9))
            p.drawText(QtCore.QRect(int(px0) - 4, ruler_top - 20, 120, 18), int(Qt.Qt.AlignLeft | Qt.Qt.AlignVCenter),
                       '近 %.0f cm' % x0)
            p.drawText(QtCore.QRect(int(px1) - 76, ruler_top - 20, 80, 18), int(Qt.Qt.AlignRight | Qt.Qt.AlignVCenter),
                       '远 %.0f cm' % x1)

    return ReadoutW


def _mk_trace():
    class TraceW(Qt.QWidget):
        """自绘滚动轨迹（最近 10 s）：距离 / 速度 / 多普勒 / 回波幅度(对数)。
        不用 qtgui 的 time_sink：它要把整段缓冲填满才重画一次，10 s 缓冲在 1 kS/s 下就是 10 s 才刷新。"""
        NPTS, STEP = 2000, 5                          # 2000 点 × 5 ms = 10 s

        def __init__(self, app):
            Qt.QWidget.__init__(self)
            self.app = app
            self.setMinimumHeight(300)

        def _panel(self, p, y0, hh, left, right, title, unit, lo, hi, data, color, ticks, lab_all=False, tick_fmt=None):
            n = self.NPTS
            pw = right - left
            p.setPen(QtGui.QColor('#d0d7de'))
            p.setFont(Qt.QFont('Sans', 8))
            for val in ticks:
                yy = y0 + hh - (val - lo) / float(hi - lo) * hh
                p.drawLine(QtCore.QPointF(left, yy), QtCore.QPointF(right, yy))
                if lab_all or val != lo:                 # 底边刻度与下一面板的顶边刻度重叠：只画线不标数
                    p.setPen(QtGui.QColor(COL_DIM))
                    lab = tick_fmt(val) if tick_fmt else ('%.4g' % val)
                    p.drawText(QtCore.QRect(2, int(yy) - 9, int(left) - 8, 18), int(Qt.Qt.AlignRight | Qt.Qt.AlignVCenter), lab)
                p.setPen(QtGui.QColor('#d0d7de'))
            with np.errstate(invalid='ignore', divide='ignore'):
                yv = y0 + hh - (data - lo) / float(hi - lo) * hh
            xv = left + np.arange(n) * (pw / (n - 1.0))
            ok = np.isfinite(yv) & np.isfinite(xv)
            p.save()
            p.setClipRect(QtCore.QRectF(left, y0, pw, hh))
            if ok.any():
                idx = np.flatnonzero(ok)
                brk = np.flatnonzero(np.diff(idx) > 1)
                starts = np.r_[idx[0], idx[brk + 1]]
                ends = np.r_[idx[brk], idx[-1]]
                p.setPen(QtGui.QColor(color))
                for a, b in zip(starts, ends):
                    if b > a:
                        p.drawPolyline(QtGui.QPolygonF(list(map(QtCore.QPointF, xv[a:b + 1].tolist(), yv[a:b + 1].tolist()))))
                    else:
                        p.drawPoint(QtCore.QPointF(float(xv[a]), float(yv[a])))
            p.restore()
            p.setPen(QtGui.QColor(color))
            p.setFont(Qt.QFont('Sans', 9))
            p.drawText(QtCore.QRectF(left + 4, y0 + 1, 300, 16), int(Qt.Qt.AlignLeft | Qt.Qt.AlignVCenter), '%s (%s)' % (title, unit))

        def paintEvent(self, ev):
            p = QtGui.QPainter(self)
            p.fillRect(self.rect(), QtGui.QColor('#ffffff'))
            x, v, fd, st, a = self.app.view.win(self.NPTS, self.STEP)
            w, h = self.width(), self.height()
            left, right, top, bot = 58.0, float(w - 12), 4.0, 18.0
            hh = (h - top - bot) / 4.0 - 3.0
            n = self.NPTS
            step_px = (right - left) / (n - 1.0)
            p.setPen(QtGui.QColor('#e5e9ee'))
            for j in range(1, 5):                       # 时间格线：每 2 s
                xp = left + (n - 1 - j * 400) * step_px
                if xp > left:
                    p.drawLine(QtCore.QPointF(xp, top), QtCore.QPointF(xp, h - bot))
            for j in range(1, 5):                       # 面板分隔
                yy = top + j * (hh + 3.0) - 1.5
                p.drawLine(QtCore.QPointF(left, yy), QtCore.QPointF(right, yy))
            p.setPen(QtGui.QColor(COL_DIM))
            p.setFont(Qt.QFont('Sans', 8))
            for j in range(0, 5):
                xp = left + (n - 1 - j * 400) * step_px
                if xp > left + 40:                       # 最左一格会压到纵轴刻度，不标
                    p.drawText(QtCore.QRectF(xp - 30, h - bot, 60, 16), int(Qt.Qt.AlignHCenter | Qt.Qt.AlignVCenter),
                               ('−%d s' % (2 * j)) if j else '现在')
            c = self.app.core
            pr = self.app.p
            # ① 距离
            ymax = max(60.0, pr.fade2_cm + 10.0)
            self._panel(p, top, hh, left, right, '距离（远离天线）', 'cm', 0.0, ymax, x, '#1f77b4', [0, 15, 30, 45] if ymax <= 60 else [0, 30, 60])
            ok = np.isfinite(st) & (st > 0.5)                # 顶部"已检出"色带
            if ok.any():
                idx = np.flatnonzero(ok)
                brk = np.flatnonzero(np.diff(idx) > 1)
                for a0, b0 in zip(np.r_[idx[0], idx[brk + 1]], np.r_[idx[brk], idx[-1]]):
                    p.fillRect(QtCore.QRectF(left + a0 * step_px, top, (b0 - a0 + 1) * step_px, 3), QtGui.QColor(COL_ACC))
            p.setPen(QtGui.QColor('#8b949e'))
            p.drawLine(QtCore.QPointF(left, top + hh - pr.x_cal_cm / ymax * hh), QtCore.QPointF(right, top + hh - pr.x_cal_cm / ymax * hh))
            # ② 速度
            y1 = top + hh + 3.0
            self._panel(p, y1, hh, left, right, '速度（+靠近 / −远离）', 'cm/s', -30.0, 30.0, v, '#2ca02c', [-30, -15, 0, 15, 30])
            # ③ 多普勒（按频段自适应量程）
            y2 = y1 + hh + 3.0
            dmax = 2.0 if pr.lam > 0.3 else 6.0
            self._panel(p, y2, hh, left, right, '多普勒频移', 'Hz', -dmax, dmax, fd, '#d62728', [-dmax, -dmax / 2, 0, dmax / 2, dmax])
            # ④ 回波幅度（对数，自动量程）
            y3 = y2 + hh + 3.0
            with np.errstate(invalid='ignore', divide='ignore'):
                la = np.log10(np.where(a > 0, a, np.nan))
            fin = np.isfinite(la)
            if fin.any():
                lo10 = math.floor(float(np.nanmin(la)))
                hi10 = max(math.ceil(float(np.nanmax(la))), lo10 + 2)
                lo, hi = 10.0 ** lo10, 10.0 ** hi10
            else:
                lo, hi, lo10, hi10 = 1e-4, 1.0, -4, 0
            ticks = list(range(int(lo10), int(hi10) + 1))
            self._panel(p, y3, hh, left, right, '回波幅度 |e|（对数）', '', float(lo10), float(hi10), la, '#6f42c1',
                        ticks, lab_all=True, tick_fmt=lambda v: '%.4g' % (10.0 ** v))
            thr = c.thr_lo
            if np.isfinite(thr) and lo <= thr <= hi:
                yy = y3 + hh - (math.log10(thr) - lo10) / float(hi10 - lo10) * hh
                p.setPen(QtGui.QColor(COL_WARN))
                p.setFont(Qt.QFont('Sans', 8))
                for xx in range(int(left), int(right), 12):     # 虚线：当前检测门限
                    p.drawLine(QtCore.QPointF(xx, yy), QtCore.QPointF(min(xx + 6, right), yy))
                p.drawText(QtCore.QRectF(right - 150, yy - 14, 146, 14), int(Qt.Qt.AlignRight | Qt.Qt.AlignBottom), '检测门限')

    return TraceW


def _spectro_lut():
    """256 级色标（黑→蓝→青→绿→黄→红→白），numpy 插值一次算好。"""
    stops = np.array([[0, 0, 0], [0, 0, 140], [0, 170, 255], [0, 210, 90], [250, 230, 0], [255, 60, 0], [255, 255, 255]], float)
    pos = np.linspace(0.0, 1.0, len(stops))
    t = np.linspace(0.0, 1.0, 256)
    return np.stack([np.interp(t, pos, stops[:, k]) for k in range(3)], axis=1).astype(np.uint8)


def _mk_spec():
    class SpecW(Qt.QWidget):
        """上：多普勒谱（最近 0.3 s 平均，分辨率 1.95 Hz）；下：时频图（最近 10 s，每 0.1 s 一帧）。都显示 ±60 Hz。
        数据来自 View 里的残差 e（已减去静态杂波），所以峰的位置就是手的多普勒频移。"""
        NFFT, HOP, NF, SPAN, DR = 512, 100, 100, 60.0, 60.0
        freqs = np.fft.fftshift(np.fft.fftfreq(NFFT, 1.0 / 1000.0))
        sel = np.where(np.abs(freqs) <= SPAN + 1e-6)[0]
        LUT = _spectro_lut()

        def __init__(self, app):
            Qt.QWidget.__init__(self)
            self.app = app
            self.setMinimumHeight(320)
            self.wfn = np.hanning(self.NFFT).astype(np.float32)

        def _frame(self, p, y0, hh, left, right):
            fx = left + (self.freqs[self.sel] + self.SPAN) / (2 * self.SPAN) * (right - left)
            p.setPen(QtGui.QColor('#e5e9ee'))
            p.setFont(Qt.QFont('Sans', 8))
            for f0 in (-60.0, -30.0, 0.0, 30.0, 60.0):
                xx = left + (f0 + self.SPAN) / (2 * self.SPAN) * (right - left)
                p.setPen(QtGui.QColor('#c9d1d9' if f0 == 0 else '#e5e9ee'))
                p.drawLine(QtCore.QPointF(xx, y0), QtCore.QPointF(xx, y0 + hh))
                p.setPen(QtGui.QColor(COL_DIM))
                p.drawText(QtCore.QRectF(xx - 30, y0 + hh, 60, 14), int(Qt.Qt.AlignHCenter | Qt.Qt.AlignVCenter), '%+g' % f0)
            fd = self.app.cur[2]
            if self.app.cur[3] > 0.5 and np.isfinite(fd) and abs(fd) <= self.SPAN:
                xx = left + (fd + self.SPAN) / (2 * self.SPAN) * (right - left)
                p.setPen(QtGui.QColor(COL_ACC))
                p.drawLine(QtCore.QPointF(xx, y0), QtCore.QPointF(xx, y0 + hh))
            return fx

        def paintEvent(self, ev):
            p = QtGui.QPainter(self)
            p.fillRect(self.rect(), QtGui.QColor('#ffffff'))
            w, h = self.width(), self.height()
            left, right = 62.0, float(w - 14)
            gap, top, bot = 30.0, 6.0, 16.0
            hh = (h - top - bot - gap) / 2.0
            e, fill = self.app.view.e_win(self.NFFT + self.HOP * (self.NF - 1))
            starts = np.arange(self.NF) * self.HOP + (len(e) - (self.NF - 1) * self.HOP - self.NFFT)
            fr = e[starts[:, None] + np.arange(self.NFFT)[None, :]] * self.wfn
            okf = starts >= len(e) - fill                        # 整帧都已收到
            S = np.fft.fftshift(np.abs(np.fft.fft(fr, axis=1)) ** 2, axes=1)[:, self.sel]
            dB = 10.0 * np.log10(S + 1e-30)
            if not okf.any():
                return
            hi = float(dB[okf].max())
            lo = hi - self.DR
            # ---- 时频图 ----
            y0 = top + hh + gap
            img = dB.T[::-1, :]                                   # 行：+60 Hz 在上；列：旧→新
            k = np.clip((img - lo) / self.DR, 0.0, 1.0)
            k[:, ~okf] = 0.0
            rgb = self.LUT[(k * 255.0 + 0.5).astype(np.uint8)]
            rgba = np.empty(rgb.shape[:2], np.uint32)
            rgba[:] = 0xff000000 | (rgb[:, :, 0].astype(np.uint32) << 16) | (rgb[:, :, 1].astype(np.uint32) << 8) | rgb[:, :, 2]
            fx = self._frame(p, y0, hh, left, right)
            p.setRenderHint(QtGui.QPainter.SmoothPixmapTransform)
            p.drawImage(QtCore.QRectF(left, y0, right - left, hh), QtGui.QImage(rgba.data, rgba.shape[1], rgba.shape[0], QtGui.QImage.Format_RGB32).copy())
            p.setRenderHint(QtGui.QPainter.SmoothPixmapTransform, False)
            p.setPen(QtGui.QColor(COL_DIM))
            p.setFont(Qt.QFont('Sans', 9))
            p.drawText(QtCore.QRectF(left + 4, y0 + 1, 400, 16), int(Qt.Qt.AlignLeft | Qt.Qt.AlignVCenter), '时频图：最近 10 s（右端=现在），色标 60 dB')
            p.drawText(QtCore.QRectF(right - 140, y0 + 1, 136, 16), int(Qt.Qt.AlignRight | Qt.Qt.AlignVCenter), '绿线 = 当前多普勒')
            # ---- 多普勒谱 ----
            y1 = top
            spec = dB[okf][-3:].mean(axis=0)
            yv = y1 + hh - (spec - lo) / self.DR * hh
            self._frame(p, y1, hh, left, right)
            p.setPen(QtGui.QColor('#1f4f9e'))
            p.drawPolyline(QtGui.QPolygonF(list(map(QtCore.QPointF, fx.tolist(), yv.tolist()))))
            p.setPen(QtGui.QColor(COL_DIM))
            p.setFont(Qt.QFont('Sans', 8))
            for d in (0.0, self.DR / 2, self.DR):        # 顶部=最大值 hi，底部=hi−60 dB
                p.drawText(QtCore.QRectF(2, y1 + d / self.DR * hh - 8, left - 10, 16), int(Qt.Qt.AlignRight | Qt.Qt.AlignVCenter),
                           '%.0f dB' % (hi - d))
            p.setFont(Qt.QFont('Sans', 9))
            p.drawText(QtCore.QRectF(left + 4, y1 + 1, 500, 16), int(Qt.Qt.AlignLeft | Qt.Qt.AlignVCenter), '多普勒谱 (Hz)：最近 0.3 s 平均，峰 = 手的多普勒（右=靠近）')

    return SpecW


def _mk_const():
    class ConstW(Qt.QWidget):
        """残差 e 的复平面轨迹（最近 0.5 s）。手静止是一个点；手沿视线每移动 λ/2，相位转一圈。"""

        def __init__(self, app):
            Qt.QWidget.__init__(self)
            self.app = app
            self.setMinimumHeight(200)

        def paintEvent(self, ev):
            p = QtGui.QPainter(self)
            p.fillRect(self.rect(), QtGui.QColor('#ffffff'))
            e, fill = self.app.view.e_win(500)
            if fill:
                e = e[len(e) - fill:]
            w, h = self.width(), self.height()
            side = float(min(w - 90, h - 50))
            cx, cy = w / 2.0, h / 2.0
            rmax = 1.15 * float(np.percentile(np.abs(e), 99.5)) if fill else 1.0
            rmax = max(rmax, 1e-12)
            sx = lambda z: cx + z.real / rmax * (side / 2.0)     # noqa: E731
            sy = lambda z: cy - z.imag / rmax * (side / 2.0)     # noqa: E731
            p.setRenderHint(QtGui.QPainter.Antialiasing)
            p.setPen(QtGui.QColor('#c9d1d9'))
            p.drawLine(QtCore.QPointF(cx - side / 2, cy), QtCore.QPointF(cx + side / 2, cy))
            p.drawLine(QtCore.QPointF(cx, cy - side / 2), QtCore.QPointF(cx, cy + side / 2))
            p.setBrush(QtGui.QBrush())
            cal = self.app.core.cal
            if cal is not None and cal['a'] <= rmax:
                p.setPen(QtGui.QColor('#d29922'))
                r = cal['a'] / rmax * side / 2.0
                p.drawEllipse(QtCore.QPointF(cx, cy), r, r)
                p.drawText(QtCore.QRectF(cx + r - 40, cy - 16, 90, 14), int(Qt.Qt.AlignLeft | Qt.Qt.AlignBottom), '校准幅度圆')
            if fill:
                p.setPen(QtGui.QColor('#1f4f9e'))
                p.drawPolyline(QtGui.QPolygonF(list(map(QtCore.QPointF, [sx(z) for z in e[::2]], [sy(z) for z in e[::2]]))))
                p.setBrush(QtGui.QColor('#d62728'))
                p.setPen(QtGui.QColor('#d62728'))
                p.drawEllipse(QtCore.QPointF(sx(e[-1]), sy(e[-1])), 4.0, 4.0)
            p.setPen(QtGui.QColor(COL_DIM))
            p.setFont(Qt.QFont('Sans', 9))
            p.drawText(QtCore.QRectF(6, 4, 520, 16), int(Qt.Qt.AlignLeft | Qt.Qt.AlignVCenter),
                       '残差 e（已减静态杂波）：最近 0.5 s 轨迹   满刻度 ±%.3g' % rmax)

    return ConstW


def _mk_mainwin():
    class MainWin(Qt.QMainWindow):
        def __init__(self, app):
            Qt.QMainWindow.__init__(self)
            self.app = app
            a = app.a
            self.setWindowTitle('SDR 特雷门琴  %s  f=%.1f MHz' % (a.mode, a.freq / 1e6))
            self.resize(1180, 860)
            central = Qt.QWidget()
            vbox = Qt.QVBoxLayout(central)
            self.readout = _mk_readout()(app)
            vbox.addWidget(self.readout)
            self.trace = None
            self.tabs = Qt.QTabWidget()
            vbox.addWidget(self.tabs, 1)
            # ---- 按钮行 ----
            row = Qt.QWidget()
            hbox = Qt.QHBoxLayout(row)
            self.b_cal = Qt.QPushButton('校准 (C)')
            self.b_clr = Qt.QPushButton('清除校准 (X)')
            self.b_rst = Qt.QPushButton('重学背景 (R)')
            self.b_sc = Qt.QPushButton('音阶 (M)')
            self.b_mute = Qt.QPushButton('静音 (S)')
            self.b_tx = Qt.QPushButton('停止发射 (T)')
            self.b_tx.setStyleSheet('QPushButton { color: %s; font-weight: bold; }' % COL_BAD)
            self.b_quit = Qt.QPushButton('退出 (Q)')
            btns = [(self.b_cal, lambda: app.do('cal')), (self.b_clr, lambda: app.do('clear')),
                    (self.b_rst, lambda: app.do('reset')), (self.b_sc, lambda: app.cycle_scale()),
                    (self.b_mute, lambda: app.toggle_mute())]
            if app.board_mode:                         # 仿真/回放没有发射，不显示发射按钮
                btns.append((self.b_tx, lambda: app.tx_halt('手动停止')))
            btns.append((self.b_quit, lambda: app.quit_now()))
            for b, fn in btns:
                b.clicked.connect(fn)
                hbox.addWidget(b)
            hbox.addStretch(1)
            hbox.addWidget(Qt.QLabel('音量'))
            self.sl = Qt.QSlider(QtCore.Qt.Horizontal)
            self.sl.setRange(0, 150)
            self.sl.setValue(int(app.p.vol * 100))
            self.sl.valueChanged.connect(lambda val: app.set_vol(val / 100.0))
            hbox.addWidget(self.sl)
            self.lb_sc = Qt.QLabel('')
            hbox.addWidget(self.lb_sc)
            vbox.addWidget(row)
            self.status = Qt.QLabel('启动中…')
            self.status.setWordWrap(True)
            vbox.addWidget(self.status)
            self.setCentralWidget(central)

        def refresh(self):
            self.readout.update()
            if self.trace is not None:
                self.trace.update()
            self.app.win_update()

        def keyPressEvent(self, ev):
            self.app.key(ev.text(), ev.key(), ev.modifiers())

        def closeEvent(self, ev):
            self.app.quit_now()
            ev.accept()

    return MainWin


# ======================================================================================
# 应用
# ======================================================================================
def parse_motion(s):
    k, _, rest = (s or 'sine:18,8,0.25').partition(':')
    args = tuple(float(v) for v in rest.split(',')) if rest else ()
    return (k, args)


class App(object):
    def __init__(self, a):
        self.a = a
        self.p = tb.Params(fc_hz=a.freq, ant_sep_cm=a.ant_sep, track_mode=a.track)
        self.p.scale = a.scale
        self.p.base_note = a.base_note
        self.p.cm_per_semitone = a.cm_per_semitone
        self.p.vol = a.vol
        self.quit = False
        self.n = 0
        self.n_wall = (time.time(), 0)         # 流卡死检测
        self.cur = (float('nan'), 0.0, 0.0, 0.0)
        self.view = View()
        self.audio = None
        self.core = None
        self.simrf = None
        self.src = None
        self.tx = None
        self.wd = None
        self.tx_on = False
        self.tx_total = 0.0
        self.tx_t0 = 0.0
        self.tx_next = None
        self.tx_denied = ''
        self._ser_lock = threading.Lock()             # COM9 独占：串口命令进程内互斥（并发打开会失败）
        self._rssi_busy = False                       # 占用复查在途标志（防堆积）
        self.anchor_cm = a.anchor_cm
        self.rssi = 'n/a'
        self.actions = []
        self.replay_events = []
        self.muted = False
        self.last_event = ''
        self.lat_ms = None
        self.err = None
        self.logdir = None
        self.ftrk = None
        self.fcsv = None
        self.fev = None
        self.tbg = None
        self.win = None
        self.qapp = None
        self.board_mode = a.mode in ('play', 'radar')
        self.lat_pipeline = None
        self.cal_msg_seen = None
        self._gui_tick = 0
        self.started = False
        self.wavpath = None
        self.shot_stage = -1                          # --shot：-1 不截；0 起逐页截
        self.pyb = []                           # 保活所有 Python 自定义块（GNU Radio 不持有 Python 对象引用，被回收 = 段错误）

    # ------------------------------------------------------------------ 日志
    def open_log(self):
        a = self.a
        if a.no_log:
            return
        base = a.log_dir or os.path.join(HERE, 'logs')
        self.logdir = os.path.join(base, datetime.datetime.now().strftime('%Y%m%d_%H%M%S') + '_' + a.mode)
        os.makedirs(self.logdir, exist_ok=True)
        self.ftrk = open(os.path.join(self.logdir, 'track.f32'), 'wb')
        self.fcsv = open(os.path.join(self.logdir, 'track.csv'), 'w', newline='')
        self.csvw = csv.writer(self.fcsv)
        self.csvw.writerow(['t', 'x_cm', 'v_cm_s', 'fd_hz', 'state', 'abs_e', 'pitch_hz', 'gain'])
        self.fev = open(os.path.join(self.logdir, 'events.csv'), 'w', newline='')
        self.evw = csv.writer(self.fev)
        self.evw.writerow(['n', 't', 'action'])
        self.wavpath = os.path.join(self.logdir, 'audio.wav')

    def close_log(self):
        for f in (self.ftrk, self.fcsv, self.fev):
            if f:
                f.close()
        self.ftrk = self.fcsv = self.fev = None
        if self.simrf:
            self.simrf.close()

    # ------------------------------------------------------------------ 流图线程回调
    def push(self, e, x, v, a_, fd, st, pitch, gain):
        n0 = self.n
        n = len(x)
        self.n = n0 + n
        self.n_wall = (time.time(), self.n)
        if self.audio:
            self.audio.write(pitch, gain, fd, st)
        self.view.push(e, x, v, a_, fd, st)
        self.cur = (float(x[-1]), float(v[-1]), float(fd[-1]), float(st[-1]))
        if self.ftrk:
            blk = np.empty((n, 7), np.float32)
            blk[:, 0] = x
            blk[:, 1] = v
            blk[:, 2] = fd
            blk[:, 3] = st
            blk[:, 4] = a_
            blk[:, 5] = pitch
            blk[:, 6] = gain
            self.ftrk.write(blk.tobytes())
            k0 = (-n0) % 20
            for k in range(k0, n, 20):
                i = n0 + k
                self.csvw.writerow(['%.3f' % (i / FS_NB), '%.3f' % x[k], '%.2f' % v[k], '%.2f' % fd[k], '%d' % st[k],
                                    '%.6g' % a_[k], '%.2f' % pitch[k], '%.4f' % gain[k]])
        # 流内定时动作
        if self.simrf is not None and not self.a.no_cal and n0 < SimRf.T_CAL * FS_NB <= self.n:
            self.do('cal')
        if self.simrf is not None:
            self.lat_pipeline = (self.simrf.n - self.n * 2500) / 2500.0       # 源已产出 − 跟踪器已消费 = 在途数据 (ms)
        if self.a.duration and self.n >= self.a.duration * FS_NB:
            self.quit_now()

    # ------------------------------------------------------------------ 用户动作
    def do(self, action):
        if self.core is None:
            return
        fn = {'cal': self.core.request_cal, 'clear': self.core.clear_cal, 'reset': self.core.soft_reset}.get(action)
        if fn:
            fn()
        if action == 'anchor':
            self.core.anchor_abs(self.anchor_cm)
        self.actions.append((self.n, action))
        if self.fev:
            self.evw.writerow([self.n, '%.3f' % (self.n / FS_NB), action])
        msg = {'cal': '校准请求：手掌停在 3 cm 处不动 1 秒', 'clear': '已清除校准（相对模式）',
               'reset': '重学背景：手拿开 2 秒', 'anchor': '锚定：把当前位置读作 %.1f cm' % self.anchor_cm}.get(action, action)
        self.last_event = '%.2fs  %s' % (self.n / FS_NB, msg)

    def cycle_scale(self):
        order = tb.SCALE_ORDER
        self.p.scale = order[(order.index(self.p.scale) + 1) % len(order)]
        self.core.note_cur = None
        self.last_event = '音阶: %s' % self.p.scale
        if self.win:
            self.win.lb_sc.setText('音阶 %s  基音 %s  每半音 %.2f cm' % (self.p.scale, tb.note_name(self.p.base_note), self.p.cm_per_semitone))

    def toggle_mute(self):
        self.muted = not self.muted
        if self.audio:
            self.audio.set_mute(self.muted)

    def set_vol(self, v):
        self.p.vol = v
        if self.audio:
            self.audio.set_vol(v)

    def key(self, text, key, mods):
        shift = bool(mods & QtCore.Qt.ShiftModifier)
        if text in ('q', 'Q') or key == QtCore.Qt.Key_Escape:
            self.quit_now()
        elif text in ('c', 'C'):
            self.do('cal')
        elif text in ('x', 'X'):
            self.do('clear')
        elif text in ('r', 'R'):
            self.do('reset')
        elif text in ('a', 'A'):
            self.do('anchor')
        elif text in ('m', 'M'):
            self.cycle_scale()
        elif text in ('s', 'S'):
            self.toggle_mute()
        elif text in ('v', 'V'):
            vols = (0.3, 0.6, 1.0)                    # 三档循环：0.3 → 0.6 → 1.0 → 0.3（旧版在默认 0.6 时按不动）
            i = min(range(len(vols)), key=lambda k: abs(vols[k] - self.p.vol))
            self.set_vol(vols[(i + 1) % len(vols)])
        elif text in ('t', 'T'):
            self.tx_halt('按键停止')
        elif text in ('y', 'Y'):
            self.tx_resume()
        elif key == QtCore.Qt.Key_Up:
            self.p.base_note += 12 if shift else 1
            self.core.note_cur = None
        elif key == QtCore.Qt.Key_Down:
            self.p.base_note -= 12 if shift else 1
            self.core.note_cur = None
        elif key == QtCore.Qt.Key_Right:
            self.p.cm_per_semitone *= 1.12
        elif key == QtCore.Qt.Key_Left:
            self.p.cm_per_semitone /= 1.12
        else:
            return
        if self.win:
            self.win.lb_sc.setText('音阶 %s  基音 %s  每半音 %.2f cm' % (self.p.scale, tb.note_name(self.p.base_note), self.p.cm_per_semitone))

    def quit_now(self):
        self.quit = True
        if self.qapp:
            self.qapp.quit()

    # ------------------------------------------------------------------ TX 管理（板卡模式）
    def _bc(self, args, **kw):
        return iio_gr.board_cmd((['--port', self.a.port] if self.a.port else []) + args, **kw)

    def _bc_sync(self, args, timeout=180, **kw):
        """串口命令 + 进程内互斥：Windows 侧 COM9 独占，两个 python.exe 并发打开会直接失败。"""
        with self._ser_lock:
            return self._bc(args, timeout=timeout, **kw)

    def _bc_async(self, args, timeout=120):
        """串口命令丢到后台线程：GUI 线程不再被 115200 波特的串口往返（spawn python.exe + 若干
        iio_attr，单次数秒）卡住。收尾的 txoff 走 _bc_sync，天然等所有后台命令完成。"""
        def job():
            try:
                self._bc_sync(args, timeout=timeout)
            except Exception as e:
                print('   [serial] 后台命令失败: %r' % (e,), flush=True)
        threading.Thread(target=job, daemon=True).start()

    def board_prepare(self):
        ok, txt = self._bc(['status'])
        if not ok:
            raise RuntimeError('板卡串口不通（board_ctl status 失败）')
        d = iio_gr.board_values(txt)
        print('   板卡: fs=%s rxlo=%s txlo=%s rxgain=%s txgain=%s dds=%s ensm=%s' % (
            d.get('fs'), d.get('rxlo'), d.get('txlo'), d.get('rxgain'), d.get('txgain'), d.get('dds'), d.get('ensm')))
        ok, txt = self._bc(['setup', '--freq', int(self.a.freq), '--rxgain', self.a.rxgain,
                            '--rx2gain', self.a.rx2gain, '--txgain', self.a.txgain] + (
                                ['--no-rx2'] if self.a.ref in ('direct', 'self') else []))
        if not ok:
            raise RuntimeError('板卡配置失败：%s' % txt.strip().splitlines()[-1])
        m = re.search(r'rssi=(\S+)', txt)
        if m:
            self.rssi = m.group(1)
            print('   发射前占用检查（RX-only，RSSI min/max/mean dBm）: %s' % self.rssi)
        lim = _tx_limit_for_freq(self.a.freq)
        if lim is None and not self.a.no_tx:
            raise RuntimeError('频率 %.2f MHz 不在允许辐射频段（433.05–434.79 或 2400–2483.5 MHz）内' % (self.a.freq / 1e6))
        if lim is not None and self.a.txgain > lim:
            raise RuntimeError('txgain %.2f 超过 %.2f MHz 合规上限 %.1f dB' % (self.a.txgain, self.a.freq / 1e6, lim))
        if self.a.cap > 60.0:
            self.last_event = '注意：单次辐射上限 %.0f s 超过准则 R5 的 60 s' % self.a.cap
            print('*** 注意：%s' % self.last_event)

    def tx_start_first(self):
        a = self.a
        chans = (0, 1, 2, 3) if a.ref == 'wired' else (0, 1)
        # start=False：先设好 TX 增益，再由 _tx_arm() 创建 cyclic buffer 并单次 push
        self.tx = iio_gr.TxCw(a.uri, fs=FS_RF, f_off=F_OFF, amp=32000.0, channels=chans, start=False)
        ok, txt = self._bc_sync(['txgain', '--db', a.txgain, '--freq', a.freq])
        if not ok:
            self.tx.stop()
            self.tx = None
            raise RuntimeError('TX 增益设置失败：%s' % txt.strip().splitlines()[-1])
        self._tx_arm()

    def _tx_arm(self):
        self.tx.on()
        time.sleep(0.15)                             # 等待真实载波流经窄带链路后再重置学习窗口
        self.wd = iio_gr.TxWatchdog(self.tx, self.a.cap)
        self.wd.start()
        self.tx_on = True
        self.tx_t0 = time.time()
        self.tx_next = None
        if self.a.ref == 'direct' or not self.core.warm_done:
            # 单通道直连模式（或首次开启尚未完成预热）：确保 1.5 s 预热全程采样真实 TX 载波，不被 TX 静默噪声污染
            self.core.soft_reset('TX 已开启（单通道直连）：正在学习背景 1.5 秒，请先让手离开天线')
        else:
            self.core.resume('TX 已重开：背景/校准已保留，手停稳 0.25 s 即恢复定位')
        print('*** TX 开始辐射 %s：%.1f MHz，hardwaregain %.1f dB，上限 %.0f s（%s 到时）' % (
            datetime.datetime.now().strftime('%H:%M:%S'), self.a.freq / 1e6, self.a.txgain, self.a.cap,
            '自动续开' if self.a.renew else '不续开'))

    def _tx_burst_end(self, why):
        dur = 0.0
        if self.tx_on:
            dur = time.time() - self.tx_t0
            self.tx_total += dur
            self.tx_on = False
        self.tx_next = None
        print('*** TX 静默 %s：本次 %.1f s，累计 %.1f s / 上限 %.0f s（%s）' % (
            datetime.datetime.now().strftime('%H:%M:%S'), dur, self.tx_total, self.a.total, why))

    def tx_halt(self, why):
        if self.wd:
            self.wd.cancel()
            self.wd = None
        was = self.tx is not None and self.tx.emitting
        if was:
            self.tx.off()
            self.core.freeze('TX 手动静默：跟踪已冻结（按 Y 重开）')
        self._tx_burst_end(why)
        if was:
            self._bc_async(['txgain', '--db', -89.75])   # 深度静默（串口）放后台，GUI 不卡
            self._rssi_check_async()
        self.tx_denied = 'TX 已手动置静（按 Y 可重新开启）'

    def tx_resume(self):
        if self.tx is None or self.tx_denied == '':
            return
        if self.tx_total >= self.a.total:
            return
        ok, txt = self._bc_sync(['txgain', '--db', self.a.txgain, '--freq', self.a.freq])
        if not ok:
            self.last_event = 'TX 恢复增益失败：%s' % txt.strip().splitlines()[-1]
            return
        self.tx_denied = ''
        self._tx_arm()

    def tx_tick(self):
        if self.tx is None:
            return
        if self.tx.expired:
            self.tx.expired = False
            self._tx_burst_end('到时')
            if self.a.ref == 'direct':
                self.core.freeze('TX 静默 %.0f s（占空比）；重开后将用 1.5 s 重学背景，请先拿开手' % self.a.gap)
            else:
                self.core.freeze('TX 静默 %.0f s（占空比）；重开后背景保留，手停稳即接上' % self.a.gap)
            if self.a.renew and self.tx_total + 1.0 < self.a.total:
                self.tx_next = time.time() + self.a.gap
            else:
                self.tx_denied = 'TX 配额用完或已停止续开（按 Y 可再开）'
                self._rssi_check_async()                 # 不续开（或配额尽）：间隙足够长，做占用复查
        if self.tx_next is not None and time.time() >= self.tx_next and self.tx.alive:
            self._tx_arm()

    def tx_shutdown(self):
        """会话收尾：停 DMA、TX 满衰减、DDS 归零并回读确认。"""
        if self.wd:
            self.wd.cancel()
            self.wd = None
        if self.tx is not None:
            if self.tx_on:
                self.tx_total += time.time() - self.tx_t0
                self.tx_on = False
            self.tx.stop()
            self.tx = None
        if self.board_mode:
            ok, txt = self._bc_sync(['txoff', '--powerdown'], timeout=60)
            print('   %s' % ('TX 已置静并回读确认' if ok else '!!! TX 置静回读失败，请手动执行 board_ctl.py txoff --powerdown'))

    def _rssi_check_async(self):
        """发射间隙的中程占用复查（准则 P2"后扫"的轻量版）：每次 TX 进入静默且近期不会重开时，
        在后台采一次当前频点 200 kHz RSSI，与发射前对比。TX 即将重开（读数会被自己污染）、
        已有一轮在途、或不在板卡模式时跳过。"""
        if not self.board_mode or self._rssi_busy:
            return
        if self.tx_next is not None and self.tx_next - time.time() < 10.0:
            return
        self._rssi_busy = True

        def job():
            try:
                ok, txt = self._bc_sync(['rssi'], timeout=30, echo=False)
                m = re.search(r'RSSI f=(\S+) min=(-?[\d.]+) max=(-?[\d.]+) mean=(-?[\d.]+) burst=(-?[\d.]+)', txt)
                if not m:
                    return
                if self.tx_on:
                    print('   [rssi] TX 已重开，跳过本次占用复查', flush=True)
                    return
                lo, hi, mean, burst = (float(v) for v in m.groups()[1:])
                f_mhz = float(m.group(1))
                note = ''
                mm = re.match(r'(-?[\d.]+)/(-?[\d.]+)/(-?[\d.]+)$', self.rssi or '')
                if mm and hi > float(mm.group(2)) + 6.0:
                    note = '  ⚠ 比发射前 max 高 %.0f dB——占用升高，考虑 --freq 换点后重跑' % (hi - float(mm.group(2)))
                elif burst > 10.0:
                    note = '  ⚠ burst 较大（有突发干扰）'
                print('   [rssi] 占用复查 %.3f MHz: min %.1f max %.1f mean %.1f burst %.1f%s' % (
                    f_mhz, lo, hi, mean, burst, note), flush=True)
            except Exception as e:
                print('   [rssi] 复查失败: %r' % (e,), flush=True)
            finally:
                self._rssi_busy = False
        threading.Thread(target=job, daemon=True).start()

    # ------------------------------------------------------------------ 周期任务
    def tick(self):
        self.tx_tick()
        t_last, n_last = self.n_wall
        if self.started and not self.quit and time.time() - t_last > 4.0:
            self.err = self.err or '数据流停止 4 s（流图线程异常退出，或板卡/iiod 断开）'
            self.quit_now()
        if self.win:
            self.win.refresh()

    # ------------------------------------------------------------------ 流图
    def _branch(self, port):
        """一路 2.5 MS/s → 搬到基带并 500 倍抽取（频移 FIR）→ 200 Hz 低通再 5 倍抽取（IIR）→ 1 kS/s。
        全是 GNU Radio 自带的 C++ 块，不占 Python 的 GIL。"""
        tbg = self.tbg
        xl = filter.freq_xlating_fir_filter_ccf(500, tb.fir_lp(FS_RF, 300.0, 4700.0, 60.0), F_OFF, FS_RF)
        bb, aa = sg.sos2tf(sg.butter(4, 200.0, 'low', fs=5000.0, output='sos'))
        lp = filter.iir_filter_ccd(list(bb), list(aa), False)      # 前馈 = 分子 b，反馈 = 分母 a（含首项 1）
        dc = blocks.keep_one_in_n(gr.sizeof_gr_complex, 5)
        tbg.connect(port, xl, lp, dc)
        return dc

    def build(self):
        a = self.a
        tbg = self.tbg = gr.top_block('sdr_theremin')
        # ---- 源 → NarrowProc（窄带滤波 + 跟踪）----
        if a.mode == 'sim':
            # 单通道直连仿真默认零相对本振相位噪声（与 AD9361 实测共晶振相干性一致）
            pn_sim = 0.0 if a.ref == 'direct' else 0.002
            sim = SimRf(self.p, parse_motion(a.sim_motion), snr_db=a.sim_snr, body_cm=a.sim_body, pn=pn_sim, seed=a.sim_seed,
                        truth=os.path.join(self.logdir, 'truth.csv') if self.logdir else None, realtime=not a.fast,
                        rx2_step_db=a.sim_rx2step)
            self.simrf = sim
            p1, p2 = (sim, 0), (sim, 1)
            self_ref = (a.ref == 'self')
            single_direct = (a.ref == 'direct')
        elif a.mode == 'replay':
            src = self.src = PacedSource(a.replay, FS_NB * a.speed, realtime=not a.fast)
            self.pyb.append(src)
            p1 = p2 = src
            self_ref = False
            single_direct = False
            self._load_replay_events()
        else:
            self_ref = (a.ref == 'self')
            single_direct = (a.ref == 'direct')
            one_ch = single_direct or self_ref
            self.src = iio_gr.IioRxSource(a.uri, nch=2 if one_ch else 4, block=25000, fs=FS_RF)
            p1, p2 = (self.src, 0), (self.src, 1)
        one_in = (a.mode == 'replay' or self_ref or single_direct)
        proc = self.proc = NarrowProc(self, 1 if one_in else 2, self_ref, a.chunk_ms)
        self.core = proc.core
        self.pyb.append(proc)
        if a.mode == 'replay':
            tbg.connect(p1, proc)
            while self.replay_events:                    # 建图时就把回放事件按 abs 样本号排进核心（流启动前）
                n_ev, act = self.replay_events.pop(0)
                proc.core.schedule(n_ev, act)
                self.actions.append((n_ev, act))
                if self.fev:
                    self.evw.writerow([n_ev, '%.3f' % (n_ev / FS_NB), act])
        elif self_ref or single_direct:
            tbg.connect(self._branch(p1), proc)
            if a.mode == 'sim':                          # 仿真源的第 2 路没用到，也要接上（GNU Radio 要求输出都有去处）
                tbg.connect(p2, blocks.null_sink(gr.sizeof_gr_complex))
        else:
            tbg.connect(self._branch(p1), (proc, 0))
            tbg.connect(self._branch(p2), (proc, 1))
        # 输出端口 0 q, 1 e, 2 x, 3 v, 4 |e|, 5 fd, 6 st, 7 pitch, 8 gain —— 每个端口都必须接东西
        size = [gr.sizeof_gr_complex, gr.sizeof_gr_complex] + [gr.sizeof_float] * 7
        for k in range(9):
            tbg.connect((proc, k), blocks.null_sink(size[k]))
        if self.logdir:
            tbg.connect((proc, 0), blocks.file_sink(gr.sizeof_gr_complex, os.path.join(self.logdir, 'q.cf32')))

    def _gui_sinks_all(self):
        self._gui_sinks(self.tbg, self.proc)

    def _load_replay_events(self):
        path = os.path.join(os.path.dirname(self.a.replay), 'events.csv')
        if self.a.no_cal or not os.path.exists(path):
            return
        try:
            with open(path, newline='') as f:
                for row in list(csv.reader(f))[1:]:
                    if len(row) >= 3:
                        self.replay_events.append((int(row[0]), row[2]))
            print('   回放事件: %d 条（%s）' % (len(self.replay_events), path))
        except Exception as e:
            print('   回放事件读取失败: %r' % (e,))

    def _gui_sinks(self, tbg, trk):
        """界面全部自绘（Qt 定时器 10 Hz 读 View 环形缓冲）。qtgui 的 time_sink 要填满整段缓冲才重画一次，
        waterfall 要一分钟才铺满，都不适合 1 kS/s 的慢信号。"""
        tabs = self.win.tabs
        self.trace = tabs.trace = _mk_trace()(self)
        tabs.addTab(self.trace, '轨迹（最近 10 s）')
        tabs.addTab(_mk_spec()(self), '多普勒谱 / 时频图')
        tabs.addTab(_mk_const()(self), '残差星座')

    def win_update(self):
        win = self.win
        if win is None:
            return
        win.readout.update()
        win.lb_sc.setText('音阶 %s  基音 %s  每半音 %.2f cm  %s' % (
            self.p.scale, tb.note_name(self.p.base_note), self.p.cm_per_semitone,
            '静音' if self.muted else '音量 %.0f%%' % (self.p.vol * 100)))
        c = self.core
        if c.cal_msg != self.cal_msg_seen:              # 校准/重学有结果了：提示行跟着更新
            self.cal_msg_seen = c.cal_msg
            if c.cal_msg.startswith(('校准成功', '校准失败', '背景学习完成', '⚠ 背景偏高')):
                self.last_event = '%.2fs  %s' % (self.n / FS_NB, c.cal_msg)
        parts = [self.core.cal_msg]
        if self.a.mode in ('sim', 'replay'):
            parts.append('仿真/回放 t=%.1fs' % (self.n / FS_NB))
            if self.simrf is not None:
                parts.append('真值 d=%s cm' % ('--' if not np.isfinite(self.simrf.d_now) else '%.2f' % self.simrf.d_now))
        else:
            if self.tx_on:
                parts.append('TX 发射中 剩余 %.0f s' % max(0.0, self.a.cap - (time.time() - self.tx_t0)))
            elif self.tx_next is not None:
                parts.append('TX 静默 %.0f s 后重开' % max(0.0, self.tx_next - time.time()))
            elif self.tx_denied:
                parts.append(self.tx_denied)
            else:
                parts.append('TX 静默')
            if self.a.no_tx:
                parts.append('只收不发')
            if self.src is not None:
                lv = self.src.lvl
                st_ = self.src.stats
                if self.src.nch == 2:
                    parts.append('RX1 %.1f dBFS (单通道直连)' % (20 * math.log10(max(lv[0], 1e-9))))
                else:
                    parts.append('RX1 %.1f dBFS  RX2 %.1f dBFS' % (
                        20 * math.log10(max(lv[0], 1e-9)), 20 * math.log10(max(lv[2], 1e-9))))
                if st_['late']:
                    parts.append(' refill 晚到 %d 次' % st_['late'])
                pk_max = lv[1] if self.src.nch == 2 else max(lv[1], lv[3])
                if pk_max > 0.9:
                    parts.append('⚠ 接收接近满量程，请降低 --rxgain')
        if self.audio and self.audio.lat_ms:
            lat = self.audio.lat_ms              # 已是 ms（修复旧版多乘 1000 导致误报积压）
            if lat >= 2000:                      # 秒级以上的积压 = 声卡没在消费（Windows 侧音量被静音？）
                parts.append('⚠ 音频积压 %.0f s——检查 Windows 音量/输出设备' % (lat / 1000.0))
            else:
                parts.append('音频延迟 %.0f ms' % lat)
        win.status.setText('  |  '.join(parts))
        if self.a.shot and self.shot_stage >= 0 and self.n >= 12000 * (self.a.duration / 16.0 if self.a.duration else 1.0):
            self._shot_next()                             # 界面自检：逐个标签页各截一张

    def _shot_next(self):
        """--shot 自检：第一次截当前页，之后每拍切到下一页再截，文件名加序号，截完切回第一页。"""
        win = self.win
        nt = win.tabs.count()
        try:
            name = self.a.shot
            if self.shot_stage > 0:
                name = '%s_%d.png' % (name[:-4] if name.lower().endswith('.png') else name, self.shot_stage + 1)
            win.grab().save(name)
            print('   界面截图: %s' % name)
        except Exception as e:
            print('   截图失败: %r' % (e,))
        self.shot_stage += 1
        if self.shot_stage >= nt:
            win.tabs.setCurrentIndex(0)
            self.shot_stage = -1
        else:
            win.tabs.setCurrentIndex(self.shot_stage)

    # ------------------------------------------------------------------ 入口
    def run(self):
        a = self.a
        rc = 0
        try:
            if a.mode == 'survey':
                return self.survey()
            if a.mode in ('status', 'txoff'):
                ok, txt = self._bc([a.mode])
                print(txt.strip())
                return 0 if ok else 2
            if a.mode == 'replay' and not a.replay:
                raise SystemExit('replay 需要 --replay logs/xxx/q.cf32')
            if a.mode == 'sim':
                self.board_mode = False
            self.open_log()
            print('== SDR 特雷门琴  模式 %s  %s' % (a.mode, datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S')))
            if self.board_mode:
                self.board_prepare()
            if HAS_QT and not a.no_gui:
                self.qapp = Qt.QApplication(sys.argv)
            if self.qapp is not None:
                self.win = _mk_mainwin()(self)
            self.build()
            if self.win is not None:
                self._gui_sinks_all()
                self.win.show()
                if a.shot:
                    self.shot_stage = 0
                self.timer = QtCore.QTimer()
                self.timer.timeout.connect(lambda: self.tick())
                self.timer.start(100)
            if not a.no_audio:
                wav = self.wavpath if self.logdir else None
                try:
                    self.audio = AudioVoice(FS_NB, a.latency, a.vol, 'radar' if a.mode == 'radar' else 'theremin', wav, audio=not a.fast)
                    print('   音频已开启（48 kHz，模式 %s）' % ('radar' if a.mode == 'radar' else 'theremin'))
                except Exception as e:
                    print('   音频不可用（%r），改为静音运行；修复见 排错表"没有声音"或 fix_wslg_audio.sh' % (e,))
                    self.audio = None
            if self.logdir:
                print('   日志目录: %s' % self.logdir)
            self.tbg.start()
            self.started = True
            self.n_wall = (time.time(), 0)
            print('   数据流已启动%s' % ('；TX 保持静默（--no-tx）' if a.no_tx else ''))
            if self.board_mode and not a.no_tx:
                time.sleep(1.0)                      # 先确认 RX 流正常，再升起 TX
                if self.n < 500:
                    raise RuntimeError('启动 1 s 内没有收到窄带样本，TX 不开启')
                self.tx_start_first()
            if self.qapp is not None:
                self.qapp.exec_()
            else:
                while not self.quit:
                    self.tick()
                    time.sleep(0.05)
            if self.err:
                print('!!! %s' % self.err)
                rc = 3
        finally:
            self.cleanup()
        return rc

    def cleanup(self):
        t0 = time.time()
        try:
            if self.tbg is not None:
                self.tbg.stop()
                self.tbg.wait()
        except Exception as e:
            print('   流图停止异常: %r' % (e,))
        if self.audio:
            self.audio.close()
            self.audio = None
        if self.src is not None:
            self.src.close()
        self.tx_shutdown()
        total = self.tx_total
        self.close_log()
        if self.board_mode and self.a.mode not in ('survey', 'status', 'txoff'):
            line = ('%s  mode=%s  f=%.4f MHz  txgain=%.1f dB  rxgain=%.0f dB  radiated=%.1f s  cap=%.0f renew=%d  '
                    'rssi_pre(min/max/mean)=%s  log=%s' % (
                        datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S'), self.a.mode, self.a.freq / 1e6, self.a.txgain,
                        self.a.rxgain, total, self.a.cap, self.a.renew, self.rssi, self.logdir or '-'))
            if total > 0:
                try:
                    with open(os.path.join(HERE, 'tx_sessions.log'), 'a', encoding='utf-8') as f:
                        f.write(line + '\n')
                    print('   TX 会话已记录: tx_sessions.log')
                except Exception:
                    pass
            print('   会话结束：实际辐射 %.1f s。按准则 §6：复扫频谱确认无干扰、填写记录单。' % total)
        if self.logdir:
            try:
                with open(os.path.join(self.logdir, 'meta.txt'), 'w', encoding='utf-8') as f:
                    f.write('SDR 特雷门琴会话记录\n时间: %s\n模式: %s\n参数: %r\n\n跟踪器参数: %s\n\n校准: %s\nTX 累计: %.1f s\n'
                            '发射前 RSSI: %s\n流统计: %s\n事件(样本号,类型): %s\n用户动作(样本号,动作): %s\n' % (
                                datetime.datetime.now().isoformat(), self.a.mode, vars(self.a), _params_dump(self.p), self.core.cal_msg if self.core else '',
                                total, self.rssi, getattr(self.src, 'stats', None) if self.src is not None else None,
                                self.core.events if self.core else None, self.actions))
            except Exception as e:
                print('   meta.txt 写入失败: %r' % (e,))
        print('   收尾完成（%.1f s）' % (time.time() - t0))

    # ------------------------------------------------------------------ survey
    def survey(self):
        band = '433' if 400e6 <= self.a.freq <= 470e6 else '2400'
        ok, txt = self._bc(['scan', '--band', band, '--rxgain', self.a.rxgain, '--rx2gain', self.a.rx2gain], timeout=240)
        print(txt.strip())
        wide, narrow = [], []
        for ln in txt.splitlines():
            m = re.match(r'\s*(?:\[board\]\s*)?SCANW\s+([\d.]+)\s+min=(-?[\d.]+)\s+max=(-?[\d.]+)', ln)
            if m:
                wide.append((float(m.group(1)), float(m.group(2)), float(m.group(3))))
            m = re.match(r'\s*(?:\[board\]\s*)?SCANN\s+([\d.]+)\s+min=(-?[\d.]+)\s+max=(-?[\d.]+)\s+mean=(-?[\d.]+)\s+burst=(-?[\d.]+)', ln)
            if m:
                narrow.append(tuple(float(v) for v in m.groups()))
        if wide:
            print('\n宽带占用（20 MHz 带宽 RSSI，dBm，越低越安静）：')
            for f, lo, hi in wide:
                bar = '#' * int(max(0, min(60, hi + 100)))
                print('  %7.1f MHz  min %6.1f  max %6.1f  %s' % (f, lo, hi, bar))
        if narrow:
            print('\n候选频点窄带（200 kHz，1 s）：看 burst=max-min，越小越没有突发')
            for f, lo, hi, mean, burst in narrow:
                print('  %9.3f MHz  min %6.1f  max %6.1f  mean %6.1f  burst %5.1f %s' % (
                    f, lo, hi, mean, burst, '  <-- 推荐' if f == narrow[0][0] else ''))
        if not ok:
            return 2
        return 0


def _params_dump(p):
    keys = ('scale', 'base_note', 'cm_per_semitone', 'x_cal_cm', 'range_cm', 'a_near_div', 'fade1_cm', 'fade2_cm',
            'tau_c_absent', 'tau_c_present', 'k_nf', 'k_res', 'inst_frac', 'f_d_max', 'fd_still', 't_still', 'ant_sep_cm')
    return {k: getattr(p, k) for k in keys if hasattr(p, k)}


def parse_args(argv=None):
    ap = argparse.ArgumentParser(description='SDR 特雷门琴 / CW 多普勒雷达（GNU Radio）', formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('mode', nargs='?', default='play', choices=['play', 'radar', 'sim', 'replay', 'survey', 'status', 'txoff'])
    ap.add_argument('--freq', type=float, default=2477e6, help='工作频率 Hz（433.05–434.79 或 2400–2483.5 MHz）')
    ap.add_argument('--rxgain', type=float, default=40.0, help='RX1 手动增益 dB')
    ap.add_argument('--rx2gain', type=float, default=30.0, help='RX2 手动增益 dB（单通道模式下也固定防 AGC 噪声泵浦）')
    ap.add_argument('--txgain', type=float, default=None, help='TX hardwaregain dB（默认：433M 为 -40，2.4G 为 -30）')
    ap.add_argument('--cap', type=float, default=60.0, help='单次连续辐射上限 s（准则 R5：≤60）')
    ap.add_argument('--renew', type=int, default=1, help='到时后是否自动重新开启 TX（0=不续开）')
    ap.add_argument('--gap', type=float, default=3.0, help='两次辐射之间的静默间隔 s')
    ap.add_argument('--total', type=float, default=1800.0, help='会话辐射总时长上限 s（准则 R6：≤1800/天）')
    ap.add_argument('--ant-sep', type=float, default=8.0, help='TX1 与 RX1 天线座间距 cm')
    ap.add_argument('--track', choices=['auto', 'nearfield', 'phase'], default='auto',
                    help='跟踪模式：auto=<1GHz 用近场耦合幅度模式，>=1GHz 用相位解缠模式')
    ap.add_argument('--uri', default=None, help='iiod 地址（默认自动探测 192.168.2.10:30431）')
    ap.add_argument('--port', default=None, help='板卡串口（默认 COM9）')
    ap.add_argument('--ref', choices=['direct', 'wireless', 'wired', 'self', 'none'], default='direct',
                    help='参考来源：direct=单通道 TX1→RX1 直连相干（默认，无需 RX2）；wireless/wired=需 RX2；self=自参考退化模式')
    ap.add_argument('--scale', choices=tb.SCALE_ORDER, default='free', help='音阶（运行中按 M 切换）')
    ap.add_argument('--base-note', type=int, default=84, help='校准位（3 cm）处的 MIDI 音符（84=C6）')
    ap.add_argument('--cm-per-semitone', type=float, default=1.5, help='每移动多少 cm 降一个半音')
    ap.add_argument('--vol', type=float, default=0.6)
    ap.add_argument('--latency', type=float, default=25.0, help='音频线程目标缓冲 ms')
    ap.add_argument('--chunk-ms', type=int, default=10, help='跟踪器每次处理多少毫秒的数据（越小越跟手，≥5）')
    ap.add_argument('--no-gui', action='store_true', help='无界面')
    ap.add_argument('--no-audio', action='store_true', help='不出声')
    ap.add_argument('--no-log', action='store_true', help='不写日志')
    ap.add_argument('--log-dir', default=None)
    ap.add_argument('--duration', type=float, default=0.0, help='运行 N 秒后自动退出（0=一直运行）')
    ap.add_argument('--fast', action='store_true', help='sim/replay：不限速尽快跑完')
    ap.add_argument('--speed', type=float, default=1.0, help='replay 回放倍速')
    ap.add_argument('--no-tx', action='store_true', help='板卡模式只收不发（诊断）')
    ap.add_argument('--no-cal', action='store_true', help='sim/replay 不自动校准')
    ap.add_argument('--shot', default=None, help='界面自检：运行到一半时把窗口存成 PNG（可配 QT_QPA_PLATFORM=offscreen）')
    ap.add_argument('--sim-motion', default='sine:18,8,0.25',
                    help='仿真手部动作：rest:20 | sine:中心,幅度cm,Hz | tri:d1,d2,周期s | steps:d1,d2,... | none')
    ap.add_argument('--sim-snr', type=float, default=30.0, help='仿真：45 cm 处回波信噪比 dB')
    ap.add_argument('--sim-body', type=float, default=60.0, help='仿真：躯干到天线距离 cm')
    ap.add_argument('--sim-seed', type=int, default=7)
    ap.add_argument('--sim-rx2step', type=float, default=0.0, help='仿真：RX2 参考通道每 2 s 一档增益台阶 dB（模拟 AGC 跳变，0=关）')
    ap.add_argument('--anchor-cm', type=float, default=15.0, help='A 键把当前位置重新定义为该距离 cm——'
                    '修正"校准时手掌没贴准 3 cm"造成的绝对距离整体偏移（用量尺量个已知距离后按 A）')
    ap.add_argument('--replay', default=None, help='回放的 q.cf32 文件')
    a = ap.parse_args(argv)
    if a.ref == 'none':
        a.ref = 'direct'
    if a.uri is None:
        a.uri = iio_gr.detect_uri()
    if a.txgain is None:
        a.txgain = -40.0 if 400e6 <= a.freq <= 470e6 else -30.0
    if a.chunk_ms < 5:
        print('*** --chunk-ms %d 太小：Python 块每次调用的 GIL/gateway 固定开销会让全链远低于实时，已按 5 处理' % a.chunk_ms)
        a.chunk_ms = 5
    if a.mode == 'radar':
        a.scale = 'free'
    return a


if __name__ == '__main__':
    sys.exit(App(parse_args()).run())
