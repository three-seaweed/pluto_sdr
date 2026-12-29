#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""analyze_log.py — 日志离线分析与精度实验报告（不依赖 GNU Radio）

日志目录由 theremin.py 生成（logs/YYYYmmdd_HHMMSS_模式/）：
    track.f32   float32×7 逐样本(1 kS/s)：x_cm, v_cm_s, fd_hz, state, abs_e, pitch_hz, gain
    track.csv   同上，50 Hz，给人看
    q.cf32      complex64 1 kS/s，跟踪器输入（RX1/RX2 对消前）
    truth.csv   仅仿真：t, d_cm（真值）
    events.csv  (样本号, t, 动作)：cal / clear / reset
    audio.wav   实际发出的声音

用法：
    python3 analyze_log.py logs/xxx                      总览 + 出图 overview.png
    python3 analyze_log.py logs/xxx --hold 12 15         静止保持：抖动(mm)、漂移(cm/s)、音分抖动
    python3 analyze_log.py logs/xxx --move 20 22.5 15    定时移动：20→22.5 s 手沿标尺移动 15 cm（靠近为正）
    python3 analyze_log.py logs/xxx --pend 30 40 30 20   单摆：摆长 30 cm、摆角 20°，窗口 30–40 s
    python3 analyze_log.py logs/xxx --scale 1.5          每半音厘米数（默认 1.5）
    python3 analyze_log.py logs/xxx --q                  额外画 q 的时频图（多普勒-时间）
"""
import argparse
import csv
import math
import os
import sys

import numpy as np

G = 981.0          # cm/s²


def load(logdir):
    d = {'dir': logdir}
    raw = np.fromfile(os.path.join(logdir, 'track.f32'), dtype=np.float32)
    n = len(raw) // 7
    tr = raw[:n * 7].reshape(n, 7).astype(np.float64)
    d['t'] = np.arange(n) / 1000.0
    d['x'], d['v'], d['fd'], d['st'], d['a'], d['pitch'], d['gain'] = tr.T
    tp = os.path.join(logdir, 'truth.csv')
    if os.path.exists(tp):
        with open(tp) as f_:
            rows_ = sum(1 for _ in f_) - 1
        r = np.loadtxt(tp, delimiter=',', skiprows=1, ndmin=2) if rows_ > 0 else np.zeros((0, 2))
        if len(r):
            r = r[np.isfinite(r[:, 1])]                  # 手不在场的时刻真值是 NaN
            d['tt'], d['dd'] = r[:, 0], r[:, 1]
    ep = os.path.join(logdir, 'events.csv')
    d['events'] = []
    if os.path.exists(ep):
        with open(ep, newline='') as f:
            for row in list(csv.reader(f))[1:]:
                if len(row) >= 3:
                    d['events'].append((float(row[1]), row[2]))
    d['q_path'] = os.path.join(logdir, 'q.cf32')
    return d


def win(t, t0, t1):
    return (t >= t0) & (t <= t1)


def overview(d, a):
    t, x, v, st = d['t'], d['x'], d['v'], d['st']
    print('日志: %s   时长 %.1f s   事件: %s' % (d['dir'], t[-1], ', '.join('%.1fs:%s' % e for e in d['events']) or '无'))
    on = st > 0.5
    print('检出占比 %.0f%%（%.1f s）' % (100 * on.mean(), on.sum() / 1000.0))
    if 'dd' in d:
        tt, dd = d['tt'], d['dd']
        dx = np.interp(t, tt, dd)
        dx[t < tt[0]] = np.nan                           # 第一条真值之前没有真值
        ok = on & np.isfinite(x) & np.isfinite(dx)
        tc = min([e[0] for e in d['events'] if e[1] == 'cal'] or [0.0])
        hold = ok & (t > tc + 1.1)                 # 校准前/校准中是相对模式，不参与统计
        tv = np.gradient(np.nan_to_num(dx), 0.001)  # 真值速度（d'，远离为正）
        jump = np.convolve((np.abs(tv) > 300).astype(float), np.ones(400) / 400, 'same') > 0   # 手进场/离场的跳变
        # 去掉刚停稳的 0.3 s
        mv = np.convolve((np.abs(np.gradient(np.nan_to_num(dx), 0.001)) >= 1.0).astype(float), np.ones(300) / 300, 'same') > 0
        hold &= ~mv
        if hold.any():
            err = x[hold] - dx[hold]
            print('静止段 距离误差: 均值 %+.3f cm  标准差 %.3f cm  最大 %.3f cm  (%.1f s)' % (
                err.mean(), err.std(), np.abs(err).max(), hold.sum() / 1000.0))
            # 分段列出
            segs = []
            k = 0
            idx = np.where(hold)[0]
            if len(idx):
                br = np.where(np.diff(idx) > 300)[0]
                starts = np.r_[idx[0], idx[br + 1]]
                ends = np.r_[idx[br], idx[-1]]
                for s, e in zip(starts, ends):
                    if e - s > 400:
                        segs.append('%.0fcm:%+.2f' % (np.median(dx[s:e]), np.median(x[s:e] - dx[s:e])))
                print('静止段分段(真值:误差 cm): ' + '  '.join(segs))
        mov = ok & mv & (np.abs(v) > 3.0) & ~jump & (np.abs(tv) < 60)   # 只统计正常手速（<60 cm/s）
        if mov.any():
            # 速度对比：跟踪器约定靠近为正 = -d'
            tv = -tv
            vv = np.roll(v, -25)
            e = vv[mov] - tv[mov]
            print('运动段 速度误差: 均值 %+.2f cm/s  标准差 %.2f cm/s  最大 %.2f cm/s' % (e.mean(), e.std(), np.abs(e).max()))
            # 延迟估计：互相关找最佳滞后
            best = None
            for lag in range(-100, 101, 5):
                vv2 = np.roll(v, -lag)
                m2 = mov & (np.roll(mov, -lag))
                if m2.sum() < 100:
                    continue
                c = np.corrcoef(vv2[m2], tv[m2])[0, 1]
                if best is None or c > best[1]:
                    best = (lag, c)
            if best:
                print('速度信号延迟估计: %d ms（互相关 r=%.3f；含滤波器群时延，越小说明越"跟手"）' % (best[0], best[1]))
                d['tv'] = tv
    else:
        ok = on & np.isfinite(x)
        if ok.any():
            print('距离范围 %.2f – %.2f cm，中位 %.2f cm' % (np.nanmin(x[ok]), np.nanmax(x[ok]), np.nanmedian(x[ok])))
    return


def hold_report(d, t0, t1, cps):
    m = win(d['t'], t0, t1) & (d['st'] > 0.5) & np.isfinite(d['x'])
    if m.sum() < 100:
        print('[静止 %g–%g s] 有效样本不足（%d）' % (t0, t1, m.sum()))
        return
    x, v = d['x'][m], d['v'][m]
    p2p = float(np.percentile(x, 99) - np.percentile(x, 1))
    print('[静止保持 %g–%g s]  %.1f s' % (t0, t1, m.sum() / 1000.0))
    print('   距离 均值 %.3f cm   标准差 %.3f mm   1–99%% 峰峰 %.3f mm' % (x.mean(), 10 * x.std(), 10 * p2p))
    print('   速度 均值 %+.3f cm/s   标准差 %.3f cm/s' % (v.mean(), v.std()))
    print('   音高抖动 ±%.1f 音分（每半音 %.2f cm）' % (100 * x.std() / cps, cps))
    print('   判据: 静止标准差 < 1 mm、|速度均值| < 0.5 cm/s → 通过')


def move_report(d, t0, t1, dist, cps):
    """dist: 手在 [t0,t1] 内沿标尺移动的距离(cm)，靠近为正。"""
    m = win(d['t'], t0, t1) & np.isfinite(d['x'])
    mv = win(d['t'], t0, t1) & (d['st'] > 0.5)
    if m.sum() < 100 or mv.sum() < 100:
        print('[定时移动 %g–%g s] 有效样本不足' % (t0, t1))
        return
    T = t1 - t0
    xs = d['x'][m]
    dx = float(xs[0] - xs[-1])                       # 靠近为正
    v_mean = float(np.mean(d['v'][mv]))
    v_int = float(np.trapz(d['v'][mv], d['t'][mv]))
    v_ref = dist / T
    print('[定时移动 %g–%g s]  标称位移 %+.1f cm，用时 %.2f s，标称平均速度 %+.2f cm/s' % (t0, t1, dist, T, v_ref))
    print('   位置法: 测得位移 %+.2f cm   误差 %+.2f cm (%+.1f%%)' % (dx, dx - dist, 100 * (dx - dist) / dist if dist else 0))
    print('   速度法: 平均速度 %+.2f cm/s  误差 %+.2f cm/s (%+.1f%%)   积分速度×时间 %+.2f cm' % (
        v_mean, v_mean - v_ref, 100 * (v_mean - v_ref) / v_ref if v_ref else 0, v_int))
    print('   一致性: 位置位移 − 速度积分 = %+.2f cm（应≈0，验证 多普勒 = d(距离)/dt）' % (dx - v_int))
    print('   音高变化: %.1f 个半音（每半音 %.2f cm）' % (dx / cps, cps))


def pend_report(d, t0, t1, L_cm, theta_deg):
    """单摆: 最大速度 v = θ0·sqrt(g·L)，周期 T = 2π·sqrt(L/g)。窗口内取各摆动峰的中位数。"""
    m = win(d['t'], t0, t1) & (d['st'] > 0.5)
    if m.sum() < 500:
        print('[单摆 %g–%g s] 有效样本不足' % (t0, t1))
        return
    th = math.radians(theta_deg)
    L = L_cm / 100.0
    v_th = 100 * th * math.sqrt(9.81 * L)            # cm/s
    T_th = 2 * math.pi * math.sqrt(L / 9.81)
    t = d['t'][m]
    v = np.abs(d['v'][m])
    # 峰值检测：局部极大且间隔 > 0.3·T
    sep = int(0.3 * T_th * 1000)
    peaks = []
    last = -10 ** 9
    for i in range(1, len(v) - 1):
        if v[i] >= v[i - 1] and v[i] > v[i + 1] and v[i] > 5.0 and (i - last) > sep:
            peaks.append((i, v[i]))
            last = i
    # 合并过近的峰：只保留最高的
    vals = np.array([p[1] for p in peaks]) if peaks else np.array([])
    # 零交叉求周期
    s = np.sign(d['v'][m])
    zc = np.where((s[:-1] <= 0) & (s[1:] > 0))[0]
    per = np.diff(zc) / 1000.0 if len(zc) > 2 else np.array([])
    print('[单摆 %g–%g s]  摆长 %.1f cm  摆角 %.0f°' % (t0, t1, L_cm, theta_deg))
    print('   理论: 最大速度 %.2f cm/s（小角度近似）  周期 %.3f s' % (v_th, T_th))
    if len(vals):
        vp = float(np.median(vals))
        print('   实测: 最大速度中位数 %.2f cm/s（%d 个峰，范围 %.1f–%.1f）  误差 %+.1f%%' % (
            vp, len(vals), vals.min(), vals.max(), 100 * (vp - v_th) / v_th))
        print('         各峰标准差 %.2f cm/s（重复性）' % vals.std())
    if len(per):
        print('   实测: 周期中位数 %.3f s（%d 个周期）  误差 %+.1f%%' % (
            float(np.median(per)), len(per), 100 * (float(np.median(per)) - T_th) / T_th))
    print('   注: 单摆测的是速度峰值——手随摆运动时在最高点速度为 0、最低点最大。')


def plot(d, a, outdir):
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    plt.rcParams['font.sans-serif'] = ['AR PL UMing CN', 'Noto Sans CJK SC', 'WenQuanYi Micro Hei', 'DejaVu Sans']
    plt.rcParams['axes.unicode_minus'] = False
    t, x, v, fd, st = d['t'], d['x'], d['v'], d['fd'], d['st']
    nrow = 4 if a.q else 3
    fig, ax = plt.subplots(nrow, 1, figsize=(12, 3.0 * nrow), sharex=True)
    ax[0].plot(t, x, lw=0.8, color='#1f77b4', label='跟踪距离 x')
    if 'dd' in d:
        ax[0].plot(d['tt'], d['dd'], '--', lw=0.9, color='#999999', label='真值')
    ax[0].set_ylabel('距离 cm')
    ax[0].grid(alpha=0.3)
    ax[0].legend(loc='upper right', fontsize=8)
    ax[1].plot(t, v, lw=0.8, color='#2ca02c', label='速度（靠近为正）')
    if 'tv' in d:
        tv = d['tv'].copy()
        tv[np.abs(tv) > 300] = np.nan
        ax[1].plot(t, np.roll(tv, 25), '--', lw=0.9, color='#999999', label='真值')
        ax[1].set_ylim(-1.6 * np.nanmax(np.abs(np.r_[tv, v])), 1.6 * np.nanmax(np.abs(np.r_[tv, v])))
    ax[1].set_ylabel('速度 cm/s')
    ax[1].grid(alpha=0.3)
    ax[1].legend(loc='upper right', fontsize=8)
    ax[2].plot(t, fd, lw=0.8, color='#d62728')
    ax[2].set_ylabel('多普勒 Hz')
    ax[2].grid(alpha=0.3)
    ax[-1].set_xlabel('时间 s')
    if a.q and os.path.exists(d['q_path']):
        q = np.fromfile(d['q_path'], dtype=np.complex64)
        # 去掉慢变的杂波：减去 0.5 s 滑动平均，得到多普勒谱
        k = 500
        c = np.convolve(q, np.ones(k) / k, mode='same')
        e = q - c
        nfft = 512
        hop = 100
        nf = (len(e) - nfft) // hop
        if nf > 1:
            S = np.array([np.abs(np.fft.fftshift(np.fft.fft(e[i * hop:i * hop + nfft] * np.hanning(nfft)))) for i in range(nf)])
            S = 20 * np.log10(S.T + 1e-12)
            S -= S.max()
            te = (np.arange(nf) * hop + nfft / 2) / 1000.0
            fe = np.fft.fftshift(np.fft.fftfreq(nfft, 1 / 1000.0))
            ax[3].pcolormesh(te, fe, S, vmin=-60, vmax=0, cmap='viridis', shading='auto')
            ax[3].set_ylim(-80, 80)
            ax[3].set_ylabel('多普勒 Hz')
            ax[3].set_xlabel('时间 s')
    for k2 in range(nrow):
        for (te, name) in d['events']:
            ax[k2].axvline(te, color='k', ls=':', lw=0.8)
    fig.tight_layout()
    out = os.path.join(outdir, 'overview.png')
    fig.savefig(out, dpi=110)
    print('图: %s' % out)


if __name__ == '__main__':
    ap = argparse.ArgumentParser(description='SDR 特雷门琴日志分析')
    ap.add_argument('logdir')
    ap.add_argument('--hold', nargs=2, type=float, metavar=('T0', 'T1'))
    ap.add_argument('--move', nargs=3, type=float, metavar=('T0', 'T1', 'DIST_CM'))
    ap.add_argument('--pend', nargs=4, type=float, metavar=('T0', 'T1', 'L_CM', 'THETA_DEG'))
    ap.add_argument('--scale', type=float, default=1.5, help='每半音厘米数')
    ap.add_argument('--q', action='store_true', help='画 q 的多普勒时频图')
    ap.add_argument('--out', default=None)
    a = ap.parse_args()
    d = load(a.logdir)
    if len(d['t']) < 100:
        print('日志 %s 没有数据（track.f32 为空）' % a.logdir)
        sys.exit(1)
    overview(d, a)
    if a.hold:
        hold_report(d, a.hold[0], a.hold[1], a.scale)
    if a.move:
        move_report(d, a.move[0], a.move[1], a.move[2], a.scale)
    if a.pend:
        pend_report(d, a.pend[0], a.pend[1], a.pend[2], a.pend[3])
    try:
        plot(d, a, a.out or a.logdir)
    except Exception as e:
        print('绘图失败: %r' % (e,))
