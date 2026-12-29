#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""theremin_blocks.py — SDR 特雷门琴的自定义 GNU Radio 处理模块

信号模型（单载波连续波 CW 雷达，零中频 I/Q 解调）：
    发射 f_c 的单音；手把一部分能量反射回来，回波相对"直漏参考"的相位
        φ = -2π·L/λ ,  L = 手到 TX 天线 + 手到 RX 天线的路径长
    → 手沿视线每移动 λ/2 (2.4GHz 时 6.1 cm) 相位转一整圈；相位对时间的导数就是多普勒：
        f_d = (1/2π)·dφ/dt = 2·v/λ·cos(β/2)   (靠近为正，β 为收发分置角)
    本板 TX/RX 是两个独立本振，相对相位随机游走；所以用 RX2 做"相干参考"：
        q[n] = RX1[n] / RX2[n]   —— 两个通道共用同一 RX 本振、同一 TX 信号，
        本振相位噪声逐样本共模抵消，q = C(直漏+静态杂波) + E(手回波) + 噪声。

模块清单：
  fir_lp()            Kaiser 低通 FIR 设计（给 GNU Radio freq_xlating_fir_filter_ccf 用）
  SelfReference       无 RX2 时的退化模式：单通道本振跟踪（只能测"运动"，静止的手看不到正交分量）
  EchoTrackerCore     纯算法核心（无 GNU Radio 依赖，便于仿真/回放验证）。窄带滤波由 theremin.py 的
                      C++ 链承担、输出分发由 NarrowProc（全链唯一 Python 块）承担、音频由
                      audio_voice.AudioVoice 承担——早期分块包装（EchoTracker/LpfIir/ThereminSynth）
                      已随"GIL 合块"重构删除，勿再复用。
  SimScene            1 kS/s 复数 q[n] 仿真场景（无板卡也能跑通整条链路）
"""
import collections
import math

import numpy as np
from gnuradio import gr
from scipy import signal as sg

C0 = 299792458.0


def fir_lp(fs, fp, fstop, atten=60.0):
    """Kaiser 窗低通 FIR：通带 0~fp Hz，阻带 fstop Hz 起衰减 ≥ atten dB。线性相位，群时延 = (N-1)/2。"""
    ntaps, beta = sg.kaiserord(atten, (fstop - fp) / (fs / 2.0))
    ntaps |= 1
    return sg.firwin(ntaps, 0.5 * (fp + fstop), window=('kaiser', beta), fs=fs).astype(np.float32)


def note_name(n):
    """MIDI 音符号 → 名字（如 60 → C4）。"""
    names = ['C', 'C#', 'D', 'D#', 'E', 'F', 'F#', 'G', 'G#', 'A', 'A#', 'B']
    k = int(round(n))
    return '%s%d' % (names[k % 12], k // 12 - 1)


def midi_to_hz(n):
    return 440.0 * 2.0 ** ((np.asarray(n, dtype=np.float64) - 69.0) / 12.0)


def wrap_pi(a):
    return (a + np.pi) % (2 * np.pi) - np.pi


def cmath_phase(z):
    return math.atan2(z.imag, z.real)


SCALES = {
    'free': None,
    'chromatic': [0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11],
    'major': [0, 2, 4, 5, 7, 9, 11],
    'pentatonic': [0, 2, 4, 7, 9],
}
SCALE_ORDER = ['free', 'major', 'chromatic', 'pentatonic']


class Params:
    """可运行时修改的参数集（GUI 按键 / CLI）。长度单位 cm，时间 s。"""

    def __init__(self, fc_hz=2477e6, ant_sep_cm=8.0, track_mode='auto'):
        self.lam = C0 / fc_hz                      # 波长 (m)
        self.ant_sep_cm = ant_sep_cm               # TX1 与 RX1 天线座间距
        self.fs_n = 1000.0                         # 窄带采样率
        if track_mode == 'auto':
            self.track_mode = 'nearfield' if fc_hz < 1e9 else 'phase'
        else:
            self.track_mode = track_mode
        # —— 近场幅度/耦合模式参数（<1 GHz 如 433 MHz：手距 2–30 cm 为电抗近场，相位仅转 ~20°，幅度跨越 10+ 倍）——
        self.nf_gamma = 2.5                        # |E| = a_cal * (l2(x_cal)/l2(x))^nf_gamma；按 A 两点标定自动拟合
        self.tau_e_nf = 0.060                      # 近场复残差平滑时间常数 (s)：抑制 50 Hz 工频与宽带噪声
        self.nf_vel_win = 0.080                    # 近场速度平滑窗口 (s)：v = -dx/dt
        # —— 杂波对消 / 检测 ——
        self.tau_c_absent = 0.30
        self.tau_c_present = 600.0                 # 有目标时近似冻结（τ 很长），静止的手不会被吸进杂波图
        self.tau_a = 0.030
        # 瞬时有效性门限的参考幅度 env：
        #   已校准：env = r̂·a_cal·(l0/l2(x))²（"距离-幅度模型"×慢变反射强度因子，手掌朝向/形状靠 r̂ 跟踪）
        #   未校准：退化为快充慢放的包络（放电时间常数跟随"远离速度"的 1/L² 律）
        self.tau_r_up = 0.020
        self.tau_r_hold = 0.30
        self.tau_env_up = 0.010
        self.tau_env_hold = 0.3
        self.cand_tol = 0.8                         # 塌陷后"候选确认"的相位容差 (rad)
        self.k_nf = 3.0
        self.k_res = 10.0                          # 参与跟踪的回波至少要比"安静期残底"高 20 dB（相干残差与手回波相当时会整圈跳变）
        self.tau_res = 15.0                        # 残底最大保持的衰减时间常数
        self.thr_ratio = 1.8
        self.t_abs = 0.15
        self.warm = 1.5
        self.hold_frac = 0.12
        self.inst_frac = 0.35                      # 瞬时 |e| < 35% 近期包络 → 该样本不参与解缠（塌陷/零点期间不转圈）
        self.breath_hz = 0.0                       # 距离信号上的呼吸带陷波中心频率（默认关闭：慢速手部动作也在这个频带）
        self.breath_q = 1.0
        self.tau_nf_up = 3.0                     # 噪声底 min-hold 的上浮时间常数
        # 频率无关的速度阈值：按 λ 换算为多普勒阈值（2477 MHz 下分别为 120 / 6.0 / 0.30 Hz）
        self.v_max_cm_s = 720.0
        self.v_still_cm_s = 36.0
        self.v_motion_cm_s = 1.8
        self.f_d_max = max(30.0, 2.0 * (self.v_max_cm_s / 100.0) / self.lam)
        # —— 速度 ——
        self.v_win = 0.050
        self.v_hold = 0.150
        self.fd_still = 2.0 * (self.v_still_cm_s / 100.0) / self.lam
        self.t_still = 0.25                       # 重新进场后手停稳这么久，才用幅度粗估选圈做绝对定位
        self.t_entry_max = 2.0                    # 一直不停稳：连续跟踪这么久后也按幅度粗估定位（可能偏整圈，回到近区可纠正）
        # —— 位置 / 音阶 ——
        self.x_cal_cm = 3.0                        # 校准姿势：手掌心距两天线中点 3 cm
        self.range_cm = 55.0                       # 超过此距离视为"手离开"（门限 = 该距离处的回波幅度）
        self.a_near_div = 1.6                      # 近区门限 = 校准幅度/1.6：手回到 ~5 cm 内重锚定；2π 模糊边界(7 cm)处幅度需高出模型 4 dB 才会误锚定
        self.base_note = 84                        # 校准姿势处的音（C6）
        self.cm_per_semitone = 1.5
        self.scale = 'free'
        self.snap_hyst = 0.15
        self.fade1_cm = 20.0
        self.fade2_cm = 45.0
        self.attack = 0.015
        self.release = 0.12
        self.vol = 0.6
        self.invert_x = False                      # 手远离时相位符号与预期相反时置 True
        # —— radar 模式显示门限 ——
        self.fd_motion = 2.0 * (self.v_motion_cm_s / 100.0) / self.lam
        if self.track_mode == 'nearfield':
            # 近场模式下慢漂移跟踪，严禁快速吞掉正在靠近的手；实测单通道底噪 -52 dBc
            # tau_nf_up 拉长到 600 s，避免手在 15-20 cm 逗留时把门限顶高到 5 cm 截断
            self.tau_c_absent = 12.0
            self.tau_nf_up = 600.0
            self.k_nf = 3.0
            self.k_res = 2.5
            self.thr_ratio = 1.4
            self.t_abs = 0.25

    def path_l2(self, d_cm):
        """手在两天线中点垂线上、距中点 d_cm 时的半路径长 (cm)：sqrt(d²+(s/2)²)。"""
        h = 0.5 * self.ant_sep_cm
        return math.sqrt(d_cm * d_cm + h * h)

    def d_from_l2(self, l2_cm):
        h = 0.5 * self.ant_sep_cm
        v = l2_cm * l2_cm - h * h
        return math.sqrt(v) if v > 0 else 0.0


class EchoTrackerCore:
    """回波跟踪器核心（纯算法，无 GNU Radio 依赖）。输入 q[n]（1 kS/s 复数），逐样本输出：

    e     对消后的残差（手回波 + 噪声）
    a     |e| 的平滑值（线性幅度）
    x     手到天线中点的距离 cm（state=1 才有效，否则 NaN）
    v     径向速度 cm/s（靠近为正）
    fd    平滑后的多普勒频率 Hz
    st    0=无目标 1=有目标
    pitch 目标音高 Hz（经音阶量化）, gain 音量 [0,1]

    处理顺序（每个样本）：
      ① 杂波图 Ĉ 自适应（无目标 τ=0.3 s；有目标 τ=600 s 近似冻结，避免把手吸进杂波图）
         另持续记录"安静期"的 Ĉ（c_clean）与"残差能量最小块"的 Ĉ（c_min）；
         判为有目标的瞬间把 Ĉ 回退到 c_clean（没有则 c_min）——进场瞬间快转的回波会让
         自适应杂波图滞后一小截，不回退就永久留下一个固定偏置矢量，回波塌陷时它冒充回波乱转圈
      ② 残差 e = q - Ĉ，平滑幅度 a；参考幅度 env（已校准 = 距离-幅度模型×慢变反射因子 r̂，
         未校准 = 快充慢放包络）——它是瞬时有效性门限的参考：|e| 不到 env 的 35% 就当塌陷，不解缠
      ③ 每 50 ms 一块的残差能量：
         噪声底 = "无目标"期间块能量的"最小保持"×1.8（手经过不会顶高门限）
         残底   = "已连续安静 ≥1 s"的块能量的"最大保持"（15 s 慢衰减）——躯干呼吸等相干残差的电平
         门限 thr_lo = max(3·√噪底, 10·√残底, 校准得到的"作用距离"幅度)，thr_hi = 1.8·thr_lo，滞回 + 0.15 s 延时
      ④ 相位解缠（以上次确认样本为参考，用上一拍多普勒做预测选圈）→ 路径长变化 → 距离
         塌陷/零点后冒出的第一个样本只当"候选"，下一个样本要与它相位、幅度都对得上、还要与
         丢样前的多普勒预测对得上才累加——否则宁可保持当前位置。单个噪声样本翻不了圈
      ⑤ 近区锚定：幅度 > 校准幅度/1.6（手在 ~5 cm 内）时相位无 2π 模糊，直接取绝对相位重锚
      ⑥ 音高 = 基音 - (距离 - 校准距离)/每半音厘米数，音阶量化，音量随距离渐隐
    """

    def __init__(self, p):
        self.p = p
        self.reset()

    def reset(self):
        self.c = 0j
        self.c_clean = None                         # 最近一次"安静期"的杂波图（见 ①）
        self.c_min = None                          # 最"安静"时段（残差能量最小的 50 ms 块）结束时的杂波图快照
        self.c_abs_ref = None                      # 近场模式：首次干净空房间 |c| 参考（检测带手重学背景导致反转）
        self.e_min = float('inf')
        self.blk_e = 0.0
        self.blk_n = 0
        self.t_quiet = 0.0
        self.a_sm = 0.0
        self.e_sm = 0j                             # 近场模式复残差平滑值（用于匹配滤波投影）
        self.env = 0.0                             # 幅度包络（见 process ②）
        self.x_prev = float('nan')
        self.x_trk = float('nan')                  # 最近一次跟踪到的位置（给幅度模型用）
        self.r_hat = 1.0                           # 反射强度因子 |e|/a_model(x)
        self.r_init = False
        self.cand = None                           # 塌陷后冒出的第一个样本：只当候选，等下一个样本确认
        self.n_last_ok = -10 ** 9
        self.state = 0
        self.t_abs = 0.0
        self.e_ref = None
        self.n_ref = 0
        self.phi = 0.0
        self.fd_prev = 0.0
        self.fd_win = []                           # [(n, fd_i)]
        self.x_hist = collections.deque()          # 近场模式速度窗口：[(n, x_cm)]
        self.fd = 0.0
        self.n = 0
        self.x_off = 0.0
        self.x_off_init = False
        self.u_min = None                          # 相对模式：迄今最近点的路径等效坐标（记 0）
        self.n_lost = None                         # 上次"丢锁"时刻（样本号）
        self.sgn = 1.0
        self.kp = 1.0
        self.re_pending = False                    # 有回波但尚未确定绝对位置（圈号未定，x 无效、不出声）
        self.re_n = 0
        self.t_still_run = 0.0
        self.cal = None                            # {'a': , 'phi': }
        self.gate = 0.0
        self.note_cur = None
        self._snap_scale = None
        self.cal_req = False
        self.cal_buf = []
        self.cal_n0 = 0
        self.cal_msg = ''
        self.zero_req = False
        self.anchored = False
        self.thr_lo = float('inf')
        self.thr_hi = float('inf')
        self.a_near = float('inf')
        self.warm_done = False
        self.nf_min = 0.0                           # 最小保持式噪声底（见 _block_close）
        self.nf = 0.0
        self.nf_nblk = 0
        self.nf_hi = 0.0                           # 安静期残底能量的最大保持（见 _blocks）
        self.q_run = 0                             # 连续"无目标"的块数
        self.q_ok = 0                              # 连续"平稳"（相对既有残底没有突跳）的块数
        self.events = []
        self.n_valid = 0
        self.ev_q = []                              # (abs 样本号, 动作)：到点精确触发（回放事件）
        self.trace = None                           # 调试：设为 list 则逐样本记录内部量
        self.frozen = False                         # TX 占空比静默期：冻结一切自适应与判决（见 freeze/resume）

    # ---------------- 运行时控制（GUI 按键 / CLI 调用）----------------
    def soft_reset(self, msg='已重学背景（保留校准）；手拿开 2 秒后再放回来'):
        """TX 重新开启 / 按 R：清掉杂波图、噪底统计、解缠状态重新学习，但保留校准与干净空房间 |c| 参考。"""
        cal, a_near, c_abs_ref = self.cal, self.a_near, self.c_abs_ref
        if c_abs_ref is not None and c_abs_ref < 1e-3:
            c_abs_ref = None
        self.reset()
        self.cal, self.a_near, self.c_abs_ref = cal, a_near, c_abs_ref
        self.cal_msg = msg

    def freeze(self, msg='TX 静默：跟踪已冻结'):
        """TX 占空比进入静默（到时/手动停止）：q 即将变成纯噪声。
        冻结杂波图/噪底统计/检测/解缠——静默期间若继续自适应，3 s 就会把杂波图拖成噪声；
        若清零重学（soft_reset），每次续开都要 1.5 s warm + 0.25 s 停稳才恢复输出。
        冻结 + resume() 让续开后 ~0.4 s 接上，且背景/校准零损失。"""
        self.frozen = True
        self.state = 0
        self.fd_win = []
        self.fd = 0.0
        self.cal_msg = msg
        self.events.append((self.n, 'freeze'))

    def resume(self, msg='TX 已重开'):
        """TX 占空比重开：解除冻结。背景杂波图/噪底/校准/warm 全部保留（背景的绝对相位只取决于
        收发天线与周围物体的几何，与 TX 是否开关无关——由 RX2 相干参考保证）；
        只重置解缠参考与再进场状态：检测到手后停稳 0.25 s 重新绝对定位。"""
        self.frozen = False
        self.state = 0
        self.e_ref = None
        self.n_ref = 0
        self.cand = None
        self.fd_win = []
        self.fd = 0.0
        self.fd_prev = 0.0
        self.n_last_ok = -10 ** 9
        self.cal_msg = msg
        self.events.append((self.n, 'resume'))

    def anchor_abs(self, d_cm):
        """已校准模式下把手"当前位置"重新定义为 d_cm（A 键 / --anchor-cm）：修正校准时手掌没贴准
        3 cm 造成的绝对距离整体偏移。只平移绝对零点（x_off），不动相位连续性与解缠状态；
        幅度-距离模型的参考位置随之变化，r̂ 重采以吸收偏差。"""
        p = self.p
        if p.track_mode == 'nearfield':
            if self.cal is None:
                self.cal_msg = '标定失败：请先在 %.0f cm 处按 C 完成第一点校准' % p.x_cal_cm
                return
            if self.state != 1 or self.a_sm <= 0.0:
                self.cal_msg = '标定失败：当前没有稳定检测到手'
                return
            if d_cm > p.x_cal_cm + 1.0 and self.a_sm < self.cal['a'] * 0.92:
                gamma = math.log(self.cal['a'] / self.a_sm) / math.log(p.path_l2(d_cm) / p.path_l2(p.x_cal_cm))
                p.nf_gamma = min(max(gamma, 0.5), 5.0)
                self.x_trk = float(d_cm)
                self.x_prev = float(d_cm)
                self.cal_msg = '已两点标定（%.1f cm）：近场衰减指数 γ=%.2f' % (d_cm, p.nf_gamma)
                self.events.append((self.n, 'anchor'))
            else:
                self.cal_msg = '标定失败：请把手移到距天线 >%.0f cm 且回波低于校准点处再按 A' % (p.x_cal_cm + 1.0)
            return
        if self.cal is None:
            self.cal_msg = '锚定失败：未校准（先在 3 cm 处按 C 校准；相对模式请用归零）'
            return
        if self.state != 1 or not self.x_off_init or not np.isfinite(self.x_prev):
            self.cal_msg = '锚定失败：当前没有稳定跟踪到手'
            return
        u = self.x_off - self.sgn * self.kp * self.phi
        u_tgt = p.x_cal_cm + p.path_l2(d_cm) - p.path_l2(p.x_cal_cm)
        self.x_off = u_tgt + self.sgn * self.kp * self.phi
        self.x_trk = float(d_cm)
        self.x_prev = float(d_cm)
        self.r_init = False
        self.cal_msg = '已锚定：当前位置读作 %.1f cm' % float(d_cm)
        self.events.append((self.n, 'anchor'))

    def _abs_u(self, e, x_guess):
        """绝对相位定位（已校准）：u = x_cal − sgn·kp·wrap(angle(e) − cal_phi)，以 λ 为周期有模糊；
        在 2π 分支里选"换算成距离后离 x_guess 最近"的那个。返回路径等效坐标 u (cm)。"""
        p = self.p
        if not np.isfinite(x_guess):
            x_guess = p.x_cal_cm                 # 没有可用的粗估：只可能发生在校准位（3 cm）附近
        dphi = wrap_pi(cmath_phase(e) - self.cal['phi'])
        best = None
        for k in (-3, -2, -1, 0, 1, 2, 3):
            u = p.x_cal_cm - self.sgn * self.kp * (dphi + 2 * np.pi * k)
            x = p.d_from_l2(p.path_l2(p.x_cal_cm) + (u - p.x_cal_cm))
            x = x if u > 0.0 else -x             # u<0 的分支没有物理意义，映射成"负距离"避免与 0 混同
            err = abs(x - x_guess)
            if best is None or err < best[0]:
                best = (err, u)
        return best[1]

    def request_cal(self):
        self.cal_req = True
        self.cal_buf = []
        self.cal_n0 = self.n
        self.cal_msg = '校准中：保持手掌在 3 cm 处不动 1 秒'

    def request_zero(self):
        self.zero_req = True

    def schedule(self, n_sample, action):
        """在 abs 样本号 n_sample 精确触发的动作（回放用：push 是按块到的，直接调会晚几个块）。"""
        self.ev_q.append((int(n_sample), action))
        self.ev_q.sort()

    def clear_cal(self):
        self.cal = None
        self.x_off_init = False
        self.a_near = float('inf')
        self.r_init = False
        self.cal_msg = '已清除校准（相对模式）'

    def _apply_cal(self):
        p = self.p
        # 只用窗口的后 0.6 s：允许用户前 0.4 s 还在往位置上放。并检验"手确实静止"
        buf = self.cal_buf[-600:]
        a = np.array([v[0] for v in buf])
        e = np.array([v[1] for v in buf])
        u = e / (np.abs(e) + 1e-30)
        if p.track_mode == 'nearfield':
            if float(np.mean(a)) <= 0.0 or float(np.std(a)) > 0.20 * float(np.mean(a)):
                self.cal_msg = '校准失败：这 1 秒内手在动或回波不稳。请手掌停在 %.0f cm 处不动后再按 C' % p.x_cal_cm
                self.events.append((self.n, 'calfail'))
                return
            self.cal = {'a': float(np.median(a)), 'phi': float(np.angle(np.sum(u)))}
            self.a_near = self.cal['a'] / p.a_near_div
            self.r_init = False
            self.x_trk = float('nan')
            self.re_pending = False
            self.re_had_ref = False
            self.t_still_run = 0.0
            self.x_off_init = True
            self.cal_msg = '校准成功 |E|=%.4g（%.0f cm 处，近场模式 γ=%.2f；可移到已知距离按 A 精调斜率）' % (
                self.cal['a'], p.x_cal_cm, p.nf_gamma)
            self.events.append((self.n, 'cal'))
            return
        if abs(np.sum(u)) / len(u) < 0.985 or float(np.std(a)) > 0.15 * float(np.mean(a)):
            self.cal_msg = '校准失败：这 1 秒内手在动或回波不稳。请手掌停在 3 cm 处不动后再按 C'
            self.events.append((self.n, 'calfail'))
            return
        self.cal = {'a': float(np.median(a)),
                    'phi': float(np.angle(np.sum(u)))}
        self.a_near = self.cal['a'] / self.p.a_near_div
        self.r_init = False
        self.x_trk = float('nan')
        self.re_pending = True                   # 校准位一定在近区：下一个有效样本做绝对定位
        self.re_n = self.n
        self.re_had_ref = False
        self.t_still_run = 0.0
        self.x_off = self.p.x_cal_cm + self.sgn * self.phi * (100.0 * self.p.lam / (4 * np.pi))
        self.x_off_init = True
        self.cal_msg = '校准成功 |E|=%.4g（3 cm 处），近区门限 %.4g' % (self.cal['a'], self.a_near)
        # 噪声底统计作废重采（进场瞬态可能污染过种子）；安静期残底 nf_hi 仍然有效，保留
        self.nf_min = 0.0
        self.nf_nblk = 0
        self.nf = 0.0
        self.events.append((self.n, 'cal'))

    def _thr(self):
        p = self.p
        if p.track_mode == 'nearfield' and self.nf_nblk < 1:
            return float('inf'), float('inf')       # 绝不在未测得噪底时回退到 lo=0 触发空房间假检出
        nf_floor = p.k_nf * math.sqrt(max(self.nf, 1e-30)) if self.nf_nblk >= 1 else 0.0
        if self.nf_nblk >= 1:
            lo = nf_floor
            if self.nf_hi > 0.0:
                lo = max(lo, p.k_res * math.sqrt(self.nf_hi))
            if p.track_mode == 'nearfield':
                # 按直漏幅度比例加空房间慢漂移底线：已校准用匹配滤波投影更干净(0.40%)，未校准用复幅度(0.48%)
                k_drift = 0.0040 if self.cal is not None else 0.0048
                lo = max(lo, k_drift * abs(self.c))
        else:
            lo = 0.0 if self.cal else float('inf')     # 无噪底统计：未校准时先不判决
        hi = lo * p.thr_ratio
        if self.cal:
            # 作用距离：幅度低于 range_cm 处的回波就判"手离开"；进入门限取其 1.25 倍
            gamma = p.nf_gamma if p.track_mode == 'nearfield' else 2.0
            lim = self.cal['a'] * (p.path_l2(p.x_cal_cm) / p.path_l2(p.range_cm)) ** gamma
            if p.track_mode == 'nearfield':
                lim = max(lim, nf_floor)
            lo = max(lo, lim)
            hi = max(hi, 1.25 * lim)
        return lo, hi

    def _block_close(self, be):
        """一个 50 ms 块结束，块能量 be = mean|e|²：
        · 最小保持噪声底：新块更小则立即下压，否则以 τ=3 s 缓慢上浮（偶发强回波不会顶高门限，真实噪声升高 ~10 s 跟上）
        · 残底最大保持：只在"已连续无目标 ≥20 块(1 s)"且这一块相对既有电平没有突跳时计入"""
        p = self.p
        if self.nf_nblk == 0 or be < self.nf_min:
            self.nf_min = be
        else:
            self.nf_min *= (1.0 + 0.05 / p.tau_nf_up)
        self.nf_nblk += 1
        self.nf = 1.8 * self.nf_min
        self.q_run += 1
        if p.track_mode == 'nearfield':
            # 近场模式：严防进场瞬态块污染 nf_hi，只在能量 ≤ 4 倍最小噪声底时才更新残底
            if be <= 4.0 * max(self.nf_min, 1e-30):
                self.q_ok += 1
                if self.q_run >= 20 and self.q_ok >= 2:
                    self.nf_hi = max(be, self.nf_hi * (1.0 - 0.05 / p.tau_res))
                else:
                    self.nf_hi *= (1.0 - 0.05 / p.tau_res)
            else:
                self.q_ok = 0
                self.nf_hi *= (1.0 - 0.05 / p.tau_res)
            return
        base = max(self.nf_hi, 2.0 * self.nf_min, 1e-30)
        self.q_ok = self.q_ok + 1 if be <= 1.6 * base else 0
        if self.q_run >= 20 and self.q_ok >= 2:
            self.nf_hi = max(be, self.nf_hi * (1.0 - 0.05 / p.tau_res))
        else:
            self.nf_hi *= (1.0 - 0.05 / p.tau_res)

    # ---------------- 主处理 ----------------
    def process(self, q):
        p = self.p
        dt = 1.0 / p.fs_n
        kp = self.kp = 100.0 * p.lam / (4 * np.pi)   # cm / rad
        # cm/s per Hz：φ = −4π·l2/λ ⇒ |dl2/dt| = λ|fd|/2；视线速度的精确双站几何因子
        # sqrt(x²+h²)/x 在下面 v 输出处再乘（链式法则），这里不再叠 cos(β/2) 近似修正。
        kv = 100.0 * p.lam / 2.0
        h2 = (0.5 * p.ant_sep_cm) ** 2
        l0 = p.path_l2(p.x_cal_cm)
        sgn = -1.0 if p.invert_x else 1.0
        self.sgn = sgn
        n = len(q)
        out = {k: np.zeros(n, np.float64) for k in ('x', 'v', 'a', 'fd', 'st', 'pitch', 'gain')}
        e_out = np.empty(n, np.complex128)
        x_raw = np.full(n, np.nan)
        # ---------- 第一遍：杂波对消 / 检测 / 相位解缠 / 距离 ----------
        for i in range(n):
            z = complex(q[i])
            self.n += 1
            while self.ev_q and self.ev_q[0][0] <= self.n:      # 到点的定时动作（回放事件）逐样本精确触发
                _, act = self.ev_q.pop(0)
                {'cal': self.request_cal, 'clear': self.clear_cal, 'reset': self.soft_reset}.get(act, lambda: None)()
            if self.frozen:
                # TX 占空比静默：q 是纯噪声。冻结一切自适应与判决（杂波图/噪底/检测/解缠全部保持
                # 冻结瞬间的值），TX 重开时 resume() 原地恢复。幅度保持在冻结值，重开后几 ms 内
                # 即过检测门限（τ_a=30 ms），再进场停稳 0.25 s 完成绝对定位。
                e_out[i] = z - self.c
                out['a'][i] = self.a_sm
                out['fd'][i] = 0.0
                out['st'][i] = 0.0
                continue
            # ① 杂波图
            e = z - self.c
            ae = abs(e)
            if not self.warm_done:
                alpha = dt / 0.1
            elif p.track_mode == 'nearfield':
                # 近场模式：只在真正安静的空房间样本上慢速跟踪漂移（< 0.8*thr_lo），绝不吞掉缓慢靠近的手；有目标时完全冻结
                if self.state == 0 and (self.nf_nblk < 5 or (np.isfinite(self.thr_lo) and abs(self.e_sm) < 0.8 * self.thr_lo)):
                    alpha = dt / p.tau_c_absent
                else:
                    alpha = 0.0
            else:
                alpha = dt / (p.tau_c_absent if self.state == 0 else p.tau_c_present)
            self.c += alpha * e
            if p.track_mode == 'nearfield':
                self.e_sm += (dt / p.tau_e_nf) * (e - self.e_sm)
                if self.cal is not None:
                    # 匹配滤波：投影到校准时记录的手回波矢量方向，压制正交温漂与噪声
                    u_hr = math.cos(self.cal['phi'])
                    u_hi = math.sin(self.cal['phi'])
                    a_eff = max(0.0, self.e_sm.real * u_hr + self.e_sm.imag * u_hi)
                else:
                    a_eff = abs(self.e_sm)
                self.a_sm = a_eff
            else:
                a_eff = ae
                self.a_sm += (dt / p.tau_a) * (ae - self.a_sm)
            if self.cal is not None and np.isfinite(self.x_trk):
                # 距离-幅度模型：回波幅度应随 (l0/l2(x))² 变化，比值 r̂ 是慢变的反射强度因子
                am = self.cal['a'] * (l0 / np.sqrt(self.x_trk * self.x_trk + h2)) ** 2
                r = ae / am
                if not self.r_init:
                    self.r_hat = r
                    self.r_init = True
                tau = p.tau_r_up if r > self.r_hat else p.tau_r_hold
                self.r_hat += (dt / tau) * (r - self.r_hat)
                self.env = self.r_hat * am
            elif ae > self.env:
                self.env += (dt / p.tau_env_up) * (ae - self.env)
            else:
                tau_dec = p.tau_env_hold
                if self.state == 1 and self.fd < 0.0 and np.isfinite(self.x_prev) and self.x_prev > 1.0:
                    tau_phys = (self.x_prev * self.x_prev + h2) / (2.0 * self.x_prev * kv * (-self.fd))
                    tau_dec = min(max(tau_phys, 0.02), p.tau_env_hold)
                self.env += (dt / tau_dec) * (ae - self.env)
            # 每 50 ms 一块的残差能量：记下"最安静"那一块结束时的杂波图（启动阶段手已在场也能拿到干净快照）
            self.blk_e += (a_eff * a_eff) if p.track_mode == 'nearfield' else (ae * ae)
            self.blk_n += 1
            if self.blk_n >= 50:
                be = self.blk_e / self.blk_n
                self.blk_e = 0.0
                self.blk_n = 0
                if be < self.e_min:
                    self.e_min = be
                    self.c_min = self.c
                if self.warm_done:
                    if self.state == 0:
                        self._block_close(be)
                    else:
                        self.q_run = 0
                elif p.track_mode == 'nearfield' and self.n >= int(0.67 * p.warm * p.fs_n):
                    # 近场模式：预热后 0.5 s（杂波图已收敛）提前采噪底，确保 warm_done 瞬间 nf_nblk >= 8
                    self._block_close(be)
            e_out[i] = e
            out['a'][i] = self.a_sm
            # ③ 噪声底 / 门限 / 有无目标
            if not self.warm_done and self.n >= p.warm * p.fs_n:
                self.warm_done = True
                self.c_clean = self.c
                warned = False
                if p.track_mode == 'nearfield':
                    c_abs = abs(self.c)
                    if c_abs > 1e-3:                 # 忽略 TX 静默期间的纯底噪（~1e-5）
                        if self.c_abs_ref is None:
                            self.c_abs_ref = c_abs
                        elif c_abs > 1.025 * self.c_abs_ref:
                            self.cal_msg = '⚠ 背景偏高（学习时手可能未拿开，方向会反转）：请拿开手按 R 重学'
                            warned = True
                        elif c_abs < self.c_abs_ref:
                            self.c_abs_ref = c_abs
                if not warned:
                    if self.cal is None:
                        self.cal_msg = '背景学习完成；把手掌放到 %.0f cm 处按 C 校准' % p.x_cal_cm
                    else:
                        self.cal_msg = '背景学习完成（已保留校准），可直接演奏'
            self.thr_lo, self.thr_hi = self._thr()
            if not self.warm_done:
                self.state = 0
            elif self.state == 0 and self.a_sm > self.thr_hi:
                self.state = 1
                self.t_abs = 0.0
                self.e_ref = None
                # 判为有目标的瞬间把杂波图回退到进场前的"干净值"（优先安静期的 c_clean，其次最静块 c_min）
                if self.c_clean is not None:
                    self.c = self.c_clean
                    e = z - self.c
                elif self.c_min is not None:
                    self.c = self.c_min
                    e = z - self.c
                self.env = self.a_sm
                self.r_init = False
                self.x_trk = float('nan')
                self.cand = None
                self.n_last_ok = -10 ** 9
                # 重新进场（相位模式+有校准）：短时丢锁沿用原位置，否则等手停稳后按幅度粗估选圈
                self.re_had_ref = self.x_off_init
                self.re_pending = (self.cal is not None) and (p.track_mode != 'nearfield')
                self.re_n = self.n + 50
                self.t_still_run = 0.0
                if self.re_pending:
                    self.x_off_init = False
                self.events.append((self.n, 'detect'))
            elif self.state == 0 and self.warm_done:
                if self.thr_lo != float('inf') and self.a_sm < 0.5 * self.thr_lo:
                    self.c_clean = self.c                  # 安静：持续记下干净杂波图
                    self.t_quiet += dt
                    if self.t_quiet > 2.0:                 # 已安静 2 s：场景若变过（有人坐下/挪动东西），以现在为新基线
                        self.e_min = float('inf')
                        self.t_quiet = 0.0
                else:
                    self.t_quiet = 0.0
            elif self.state == 1:
                if self.a_sm < self.thr_lo:
                    self.t_abs += dt
                    if self.t_abs > p.t_abs:
                        self.state = 0
                        self.t_abs = 0.0
                        self.e_ref = None
                        self.cand = None
                        self.n_lost = self.n
                        if self.cal is None:
                            # 未校准：手离开后相位参考就没有意义了，下次进场重新取相对零点
                            self.x_off_init = False
                            self.u_min = None
                        self.events.append((self.n, 'lost'))
                else:
                    self.t_abs = 0.0
            out['st'][i] = self.state
            if p.track_mode == 'nearfield':
                # ---- 近场幅度/耦合模式（433 MHz 等 <1 GHz 频段）：零 2π 模糊，瞬时定位 ----
                valid = (self.state == 1 and self.a_sm >= 1.1 * self.thr_lo)
                self.re_pending = False
                self.anchored = False
                if self.state == 1:
                    if self.cal is not None:
                        ratio = max(self.cal['a'] / max(self.a_sm, 1e-12), 0.15)
                        l2 = l0 * (ratio ** (1.0 / p.nf_gamma))
                        x = min(max(p.d_from_l2(l2), 0.5), p.range_cm)
                    else:
                        # 未校准也可立即看到相对距离并出声：回波/门限 ×1→35 cm, ×30→3 cm
                        rr = max(self.a_sm / max(self.thr_lo, 1e-12), 1.0)
                        x = min(max(35.0 - 32.0 * math.log10(rr) / math.log10(30.0), 2.0), 40.0)
                    x_raw[i] = x
                    self.x_prev = x
                    self.x_trk = x
                    self.x_hist.append((self.n, x))
                    nmin_v = self.n - p.nf_vel_win * p.fs_n
                    while self.x_hist and self.x_hist[0][0] < nmin_v:
                        self.x_hist.popleft()
                    if len(self.x_hist) >= 2 and (self.n - self.x_hist[0][0]) >= 20:
                        n_old, x_old = self.x_hist[0]
                        v_nf = (x_old - x) / ((self.n - n_old) * dt)   # 靠近为正 cm/s
                    else:
                        v_nf = 0.0
                    out['v'][i] = v_nf
                    out['fd'][i] = v_nf / kv
                else:
                    self.x_hist.clear()
                    out['v'][i] = 0.0
                    out['fd'][i] = 0.0
                if self.cal_req:
                    if valid:
                        self.cal_buf.append((self.a_sm, self.e_sm))
                    if self.n - self.cal_n0 > 1.0 * p.fs_n:
                        self.cal_req = False
                        if len(self.cal_buf) > 400:
                            self._apply_cal()
                        else:
                            self.cal_msg = '校准失败：1 秒内没有稳定检测到手（|E| 太小或没对准天线）'
                continue
            # ④ 相位解缠 (phase mode)
            # 幅度门：有目标、平滑幅度过门限、瞬时幅度没有相对包络突然塌陷（多径零点/丢样/相干干扰露头）
            ok = (self.state == 1 and self.a_sm >= 1.2 * self.thr_lo and ae >= p.inst_frac * self.env)
            valid = False                             # 本次样本是否已被"确认"（参与了解缠/锚定/校准采集）
            fd_i = None
            if ok:
                self.n_valid += 1
                gap = self.n - self.n_last_ok > 1     # 上一个样本没过幅度门 = 刚从塌陷中冒出来
                self.n_last_ok = self.n
                if self.e_ref is None:
                    self.e_ref = e                    # 检测后第一个样本：只建参考，不动 phi
                    self.n_ref = self.n
                    valid = True
                elif gap and self.cand is None:
                    self.cand = (e, self.n, ae)       # 塌陷后第一个样本只当候选
                else:
                    dn = self.n - self.n_ref
                    dphi = 0.0
                    pred = 0.0
                    if dn > 0.1 * p.fs_n:
                        pass                          # 丢锁太久：以当前位置为新一圈起点（phi 保持）
                    else:
                        # 用上一拍多普勒预测这 dn 个样本的相位增量，取离预测最近的那个 2π 分支
                        raw = wrap_pi(cmath_phase(e * self.e_ref.conjugate()))
                        pred = 2 * np.pi * self.fd_prev * dt * dn
                        dphi = raw + 2 * np.pi * round((pred - raw) / (2 * np.pi))
                        fd_i = dphi / (2 * np.pi * dt * dn)
                    good = fd_i is None or abs(fd_i) <= p.f_d_max   # 物理上不可能的多普勒 = 坏样本
                    if self.cand is not None and good:
                        # 塌陷后的"确认"：与候选样本相位差符合多普勒预测、幅度相近
                        rc = wrap_pi(cmath_phase(e * self.cand[0].conjugate()))
                        pc = 2 * np.pi * self.fd_prev * dt * (self.n - self.cand[1])
                        if abs(rc - pc) > p.cand_tol or abs(ae - self.cand[2]) > 0.6 * self.cand[2]:
                            self.cand = (e, self.n, ae)   # 候选作废：当前样本当新候选
                            good = False
                        elif abs(dphi - pred) > p.cand_tol + 0.5 * abs(pred):
                            dphi, fd_i = 0.0, None          # 与丢样前的多普勒预测对不上：宁可保持当前位置
                            self.cand = None
                        else:
                            self.cand = None
                    if good:
                        self.phi += sgn * dphi
                        self.e_ref = e
                        self.n_ref = self.n
                        valid = True
                        if fd_i is not None:
                            self.fd_prev = fd_i
                            self.fd_win.append((self.n, fd_i))
            else:
                self.n_last_ok = -10 ** 9
            if self.state == 0:
                self.fd_win = []
                self.fd = 0.0
            else:
                nmin = self.n - p.v_win * p.fs_n
                while self.fd_win and self.fd_win[0][0] < nmin:
                    self.fd_win.pop(0)
                if self.fd_win:
                    self.fd = sum(v[1] for v in self.fd_win) / len(self.fd_win)
                elif self.n - self.n_ref > p.v_hold * p.fs_n:
                    self.fd = 0.0
            # ⑤ 距离
            u = self.x_off - sgn * kp * self.phi    # 路径等效距离 (cm)
            if self.state == 1 and not self.x_off_init and self.cal is None:
                self.x_off = sgn * kp * self.phi    # 首次进场（无校准）：相对模式，当前位置记 0
                u = 0.0
                self.x_off_init = True
                self.u_min = None
            if self.zero_req:
                if self.cal is not None:
                    self.cal_msg = '已校准模式下不能用归零；按 X 清除校准后才是相对模式'
                elif self.state == 1:
                    self.x_off = sgn * kp * self.phi
                    u = 0.0
                    self.u_min = None
                    self.cal_msg = '已把当前位置记为 0（相对模式）'
                else:
                    self.cal_msg = '归零失败：当前没有检测到手'
                self.zero_req = False
            l2a = l0 * math.sqrt(self.cal['a'] / max(self.a_sm, 1e-12)) if self.cal is not None else 0.0
            x_amp = math.sqrt(max(l2a * l2a - h2, 0.0))          # 回波幅度 → 距离粗估（±20%）
            if self.re_pending and self.state == 1:
                cont = (self.re_had_ref and self.n_lost is not None
                        and (self.n - self.n_lost) / p.fs_n <= 0.5)
                if cont:
                    # 短时丢锁（多径零点/丢样，≤0.5 s）：相位连续性仍成立，沿用丢锁前的位置选圈
                    if valid and self.n >= self.re_n:
                        u = self._abs_u(e, u)
                        self.x_off = u + sgn * kp * self.phi
                        self.x_off_init = True
                        self.e_ref = e
                        self.n_ref = self.n
                        self.re_pending = False
                        self.events.append((self.n, 'reentry-cont'))
                else:
                    # 长时丢锁 / 首次进场：手去了哪里不得而知。相位继续连续跟踪，但圈号等"停稳"后再选
                    # （手在动的时候幅度平滑值滞后，粗估距离会偏到相邻圈）
                    self.t_still_run = self.t_still_run + dt if (valid and abs(self.fd) < p.fd_still) else 0.0
                    t_run = (self.n - (self.re_n - 50)) / p.fs_n
                    if valid and self.n >= self.re_n and (self.t_still_run >= p.t_still or t_run >= p.t_entry_max):
                        u = self._abs_u(e, x_amp)
                        self.x_off = u + sgn * kp * self.phi
                        self.x_off_init = True
                        self.e_ref = e
                        self.n_ref = self.n
                        self.re_pending = False
                        self.events.append((self.n, 'reentry' if self.t_still_run >= p.t_still else 'reentry-guess'))
            anchored = False
            if self.cal is not None and valid and self.a_sm > self.a_near:
                # 近区（手回到 ~5 cm 内，相位无 2π 模糊）：直接取绝对相位，重新锚定，清掉累积误差
                x_guess = self.x_trk if (self.x_off_init and np.isfinite(self.x_trk)) else x_amp
                u = self._abs_u(e, x_guess)
                self.x_off = u + sgn * kp * self.phi
                self.x_off_init = True
                self.e_ref = e                         # 以后从这个样本接着解缠
                self.n_ref = self.n
                anchored = True
                self.re_pending = False
            self.anchored = anchored
            if self.state == 1:
                if self.cal is not None:
                    x = p.d_from_l2(p.path_l2(p.x_cal_cm) + (u - p.x_cal_cm)) if self.x_off_init else float('nan')
                else:
                    # 相对模式：以"迄今最近点"为 0，离开它多少路径长就读多少（cm），只能测相对位移
                    if self.u_min is None or u < self.u_min:
                        self.u_min = u
                    x = u - self.u_min
                x_raw[i] = x
                self.x_prev = x
                self.x_trk = x
            # 速度输出：多普勒 × λ/2 × 几何因子 l2/x（手沿天线中点垂线运动时，双站路径长变化比单站慢）
            if self.cal is not None and np.isfinite(self.x_prev) and self.x_prev > 2.0:
                out['v'][i] = kv * self.fd * math.sqrt(self.x_prev * self.x_prev + h2) / self.x_prev
            else:
                out['v'][i] = kv * self.fd
            out['fd'][i] = self.fd
            if self.trace is not None:
                self.trace.append((self.n, ae, self.a_sm, self.env, self.thr_lo, self.phi, self.state,
                                   ok, valid, self.cand is not None, self.x_off, anchored, self.fd_prev, self.n_ref))
            # 校准采集
            if self.cal_req:
                if valid:
                    self.cal_buf.append((self.a_sm, e))
                if self.n - self.cal_n0 > 1.0 * p.fs_n:
                    self.cal_req = False
                    if len(self.cal_buf) > 600:
                        self._apply_cal()
                    else:
                        self.cal_msg = '校准失败：1 秒内没有稳定检测到手（|E| 太小或没对准天线）'
        # ---------- 距离陷波：身体/呼吸带（胸腔起伏让身体回波慢摆，叠在距离上是 ±cm 级抖动）----------
        if p.breath_hz > 0:
            self._notch_design()
            idx = np.where(np.isfinite(x_raw), np.arange(n), -1)
            idx = np.maximum.accumulate(idx)
            xs = np.where(idx >= 0, x_raw[np.maximum(idx, 0)], self._x_last)
            self._x_last = float(xs[-1]) if len(xs) else self._x_last
            if not self._nz_init and np.isfinite(xs[0]):
                self._nz_zi = sg.lfilter_zi(self._nb, self._na) * xs[0]
                self._nz_init = True
            y, self._nz_zi = sg.lfilter(self._nb, self._na, xs, zi=self._nz_zi)
            out['x'] = np.where(np.isfinite(x_raw), y, np.nan)
        else:
            out['x'] = x_raw
        # ---------- 第二遍：音高 / 音量 ----------
        for i in range(n):
            x = out['x'][i]
            if out['st'][i] > 0.5 and np.isfinite(x):
                x_ref = p.x_cal_cm if self.cal is not None else 0.0
                nsemi = p.base_note - (x - x_ref) / p.cm_per_semitone
                nsemi = min(max(nsemi, p.base_note - 36.0), p.base_note + 3.0)
                note = self._snap(nsemi)
                vol = self._vol(x)
                self.gate = min(1.0, self.gate + dt / p.attack)
            else:
                note = p.base_note if self.note_cur is None else self.note_cur
                vol = 0.0
                self.gate = max(0.0, self.gate - dt / p.release)
                if self.gate <= 0:
                    self.note_cur = None
            out['pitch'][i] = float(midi_to_hz(note)) if note is not None else 0.0
            out['gain'][i] = vol * self.gate        # 归一化 [0,1]，音量由 AudioVoice.vol 统一乘一次（避免 vol² 衰减）
        out['e'] = e_out
        return out

    def _notch_design(self):
        if getattr(self, '_nz_f', None) == self.p.breath_hz:
            return
        self._nb, self._na = sg.iirnotch(self.p.breath_hz, self.p.breath_q, fs=self.p.fs_n)
        self._nz_f = self.p.breath_hz
        self._nz_zi = np.zeros(max(len(self._na), len(self._nb)) - 1)
        self._nz_init = False
        self._x_last = 0.0

    def _snap(self, nsemi):
        """音阶量化（带 ±snap_hyst 半音的滞后，防止在边界抖动）。"""
        p = self.p
        sc = SCALES[p.scale]
        if sc is None:
            self.note_cur = nsemi
            self._snap_scale = p.scale
            return nsemi
        root = 12.0 * math.floor(nsemi / 12.0 - 1.0)
        cands = [root + 12 * k + s for k in (0, 1, 2) for s in sc]
        best = min(cands, key=lambda c: abs(c - nsemi))
        cur = self.note_cur
        if cur is not None and self._snap_scale == p.scale and cur in cands:
            nxt = min((c for c in cands if c != cur), key=lambda c: abs(c - nsemi))
            if abs(nsemi - cur) + p.snap_hyst <= abs(nsemi - nxt):
                return cur                      # 还没越过"半程 + 滞后"，保持当前音
        self.note_cur = best
        self._snap_scale = p.scale
        return best

    def _vol(self, x):
        p = self.p
        if self.cal is None:
            return 0.85
        if x <= p.fade1_cm:
            return 1.0
        if x >= p.fade2_cm:
            return 0.0
        return (p.fade2_cm - x) / (p.fade2_cm - p.fade1_cm)

class SelfReference(gr.sync_block):
    """单通道退化模式的参考跟踪：先估收发本振频差并旋转掉，再用一阶环跟残余相位。
    只适合"运动"类实验：静止的手其正交分量会被环路吞掉，不能当位置传感器用。"""

    def __init__(self, fs=1000.0, bw=0.4):
        gr.sync_block.__init__(self, name='SelfReference', in_sig=[np.complex64], out_sig=[np.complex64])
        self.dt = 1.0 / fs
        self.th = 0.0
        self.fov = 0.0
        self.f_hat = 0.0
        self.cmag = 0j
        self.prev = None
        self.z1 = 0j
        self.alpha_th = self.dt * 2 * np.pi * bw
        self.alpha_f = self.dt / 0.5
        self.alpha_c = self.dt / 0.3

    def work(self, input_items, output_items):
        out = self.run(input_items[0])
        output_items[0][:len(out)] = out
        return len(out)

    def run(self, x):
        out = np.empty(len(x), np.complex64)
        for i in range(len(x)):
            z = complex(x[i])
            if self.prev is not None:
                self.z1 += self.alpha_f * (z * self.prev.conjugate() - self.z1)
                ac = abs(z - self.cmag)
                # 只有"安静"（交流分量远小于总幅度）时才更新频差，避免被手回波牵引
                if ac < 0.15 * (abs(self.cmag) + 1e-12):
                    self.f_hat = cmath_phase(self.z1) / (2 * np.pi * self.dt)
            self.prev = z
            self.cmag += self.alpha_c * (z - self.cmag)
            self.fov += 2 * np.pi * self.f_hat * self.dt
            w = z * complex(math.cos(-self.fov), math.sin(-self.fov))
            err = wrap_pi(cmath_phase(w) - self.th)
            self.th += self.alpha_th * err
            out[i] = w * complex(math.cos(-self.th), math.sin(-self.th))
        return out


class SimScene(gr.sync_block):
    """1 kS/s q[n] 仿真源：q = C + E(手) + B(身体呼吸) + 噪声。无板卡也能跑通整条链路。
    前 enter_s 秒无手；随后手出现在 3 cm 校准位停留 cal_s 秒（配合自动校准）；之后按 motion 运动：
      ('rest', d)  ('sine', (d0, amp_cm, hz))  ('tri', (d0, d1, period))  ('steps', ([d...], dwell))  ('none', ())"""

    def __init__(self, p, motion=('sine', (18.0, 8.0, 0.25)), C=-0.6 + 0.2j, a_cal=0.08, snr_far_db=30.0,
                 body_rel=0.4, breath_hz=0.25, seed=1, enter_s=1.0, cal_s=1.5):
        gr.sync_block.__init__(self, name='SimScene', in_sig=[], out_sig=[np.complex64])
        self.p = p
        self.motion = motion
        self.C = C
        self.a_cal = a_cal
        self.rng = np.random.default_rng(seed)
        self.body_rel = body_rel
        self.breath_hz = breath_hz
        self.fs = p.fs_n
        self.t = 0.0
        self.enter_s = enter_s
        self.cal_s = cal_s
        self.sigma = a_cal * (p.path_l2(p.x_cal_cm) / p.path_l2(45.0)) ** 2 * 10 ** (-snr_far_db / 20.0)
        self.t_cal = enter_s + 0.2                     # 程序应在此刻发自动校准

    def d_of_t(self, t):
        p = self.p
        t0 = self.enter_s + self.cal_s
        if t < self.enter_s:
            return float('nan')
        if t < t0:
            return p.x_cal_cm
        name, a = self.motion
        tt = t - t0
        if name == 'rest':
            return a[0] + (p.x_cal_cm - a[0]) * (1 - _minjerk(tt / 1.0))
        if name == 'none':
            return p.x_cal_cm
        if name == 'sine':
            d0, amp, f = a
            return d0 + amp * math.sin(2 * math.pi * f * tt) * _minjerk(tt / 2.0) + (p.x_cal_cm - d0) * (1 - _minjerk(tt / 1.0))
        if name == 'tri':
            d0, d1, T = a
            u = (tt % T) / T
            base = d0 + (d1 - d0) * (2 * u if u < 0.5 else 2 * (1 - u))
            return base + (p.x_cal_cm - base) * (1 - _minjerk(tt / 1.0))
        if name == 'steps':
            lst, dwell = a
            k = int(tt // dwell)
            k = min(k, len(lst) - 1)
            d1 = lst[k]
            d0 = p.x_cal_cm if k == 0 else lst[k - 1]
            u = (tt - k * dwell) / min(0.6, dwell / 2)
            return d0 + (d1 - d0) * _minjerk(u)
        raise ValueError(name)

    def work(self, input_items, output_items):
        n = len(output_items[0])
        p = self.p
        t = self.t + np.arange(n) / self.fs
        d = np.array([self.d_of_t(tt) for tt in t])            # cm
        l2 = np.array([p.path_l2(x) if np.isfinite(x) else 1.0 for x in d]) / 100.0   # m
        l0 = p.path_l2(p.x_cal_cm) / 100.0
        amp = self.a_cal * (l0 / l2) ** 2
        E = amp * np.exp(-1j * 4 * np.pi * l2 / p.lam)
        E[~np.isfinite(d)] = 0.0
        lb = p.path_l2(28.0) / 100.0
        B = (self.body_rel * self.a_cal * (l0 / lb) ** 2) * np.exp(1j * (0.6 * np.sin(2 * np.pi * self.breath_hz * t) - 2.1))
        q = self.C + E + B + self.sigma * (self.rng.standard_normal(n) + 1j * self.rng.standard_normal(n))
        self.t += n / self.fs
        output_items[0][:n] = q.astype(np.complex64)
        return n


def _minjerk(u):
    u = min(max(u, 0.0), 1.0)
    return u ** 3 * (10 - 15 * u + 6 * u ** 2)
