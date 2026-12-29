#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""test_tracker.py — EchoTrackerCore 仿真验证（无板卡、无 GNU Radio 依赖）

用物理一致的 q[n] = C + E(d(t)) + B(呼吸) + 噪声 喂给跟踪器，对比真值 d(t), v(t)。
    python3 test_tracker.py            # 全部场景
    python3 test_tracker.py sine       # 单个场景
时序对应真实流程：启动预热 1.5 s（手不在场）→ 安静到 2.8 s → 手进场 → 3.3 s 到达第一点。
场景（手距两天线中点的距离 d，单位 cm）：
  rest   校准后停在大约 20 cm 不动 20 s      —— 检验静止保持（零漂）
  sine   14~26 cm 来回摆动 0.25 Hz          —— 检验距离/速度跟踪
  tri    10↔25 cm 三角波扫动（±15 cm/s）    —— 检验速度精度
  steps  8/12/20/30/40/45/5/25/32/18 cm 阶梯 —— 检验走-停-走、近区重锚定
  far    45 cm 低信噪比 + 强躯干回波         —— 检验远端可用性
  gaps   20 cm 静止 + 周期性回波塌陷         —— 检验丢样/瞬时深度不丢圈
  cold   无校准冷启动                        —— 检验相对模式
  badstart  预热期手就在场（坏启动）         —— 检验"最静块快照"能否救回干净杂波图
  resync   TX 关→开（保留校准）后重新进场     —— 检验绝对相位定位（幅度粗估选圈）与 TX 开关无关性
"""
import sys
import numpy as np

import os
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from theremin_blocks import Params, EchoTrackerCore, wrap_pi

FS = 1000.0
OVR = {}                                   # 实验用：覆盖 Params 字段，如 OVR['a_near_div'] = 1.6


def path_ref(d, d0=3.0, sep=8.0):
    """相对模式的真值：相对 d0 cm 处的路径等效位移 l2(d)-l2(d0)。"""
    return np.sqrt(d * d + 16.0) - np.sqrt(d0 * d0 + 16.0)


def minjerk(u):
    u = np.clip(u, 0, 1)
    return u ** 3 * (10 - 15 * u + 6 * u ** 2)


def build(waypoints, dwell=1.5, t_arr=3.3, fs=FS):
    """waypoints: [(d_cm, move_time_s)] —— 手依次用最小加加速度曲线移到各点并停留 dwell 秒。
    返回 t, d(t)。t_arr 时刻手到达第一个点；之前 0.5 s 是进场段（从 60 cm 外移入），
    再之前手不在场（返回 nan）：预热 1.5 s + 安静 ≥1 s（让"安静期残底"统计成立）。
    t_arr=2.0 则是"预热期手就在场"的坏启动场景。"""
    segs = []
    t = t_arr
    prev = None
    for d, mt in waypoints:
        if prev is None:
            segs.append((t - 0.5, t, None, d, mt))      # 进场段：从无到有
        else:
            segs.append((t, t + mt, prev, d, mt))
            t += mt
        segs.append((t, t + dwell, d, d, 0.0))
        t += dwell
        prev = d
    T_total = t + 0.5
    tt = np.arange(0, T_total, 1.0 / fs)
    d = np.full(len(tt), np.nan)
    for (a, b, d0, d1, mt) in segs:
        m = (tt >= a) & (tt < b)
        if d0 is None:
            u = (tt[m] - a) / (b - a)
            d[m] = 60.0 + (d1 - 60.0) * minjerk(u)
        else:
            u = (tt[m] - a) / (b - a)
            d[m] = d0 + (d1 - d0) * minjerk(u)
    m = tt >= segs[-1][1]
    d[m] = waypoints[-1][0]
    return tt, d


def scene(name, t_arr=3.3):
    if name == 'rest':
        t, d = build([(3.0, 0.6), (20.0, 1.0)], dwell=1.5, t_arr=t_arr)
        t2 = np.arange(t[-1], t[-1] + 20, 1 / FS)
        d = np.concatenate([d, np.full(len(t2), 20.0)])
        t = np.concatenate([t, t2])
    elif name == 'sine':
        t, d = build([(3.0, 0.6), (20.0, 1.0)], dwell=1.5, t_arr=t_arr)
        t2 = np.arange(t[-1], t[-1] + 20, 1 / FS)
        d2 = 20.0 + 6.0 * np.sin(2 * np.pi * 0.25 * (t2 - t[-1]))
        d = np.concatenate([d, d2])
        t = np.concatenate([t, t2])
    elif name == 'tri':
        t, d = build([(3.0, 0.6), (25.0, 0.6)], dwell=1.5, t_arr=t_arr)
        t2 = np.arange(t[-1], t[-1] + 20, 1 / FS)
        T = 4.0
        u = ((t2 - t[-1]) % T) / T
        d2 = np.where(u < 0.5, 25.0 - 30.0 * u, 10.0 + 30.0 * (u - 0.5))   # 25→10→25 三角
        d = np.concatenate([d, d2])
        t = np.concatenate([t, t2])
    elif name == 'steps':
        wp = [(3.0, 0.6), (8.0, 0.5), (12.0, 0.4), (20.0, 0.5), (30.0, 0.5), (40.0, 0.5), (45.0, 0.5),
              (5.0, 0.8), (25.0, 0.6), (32.0, 0.5), (18.0, 0.5)]
        t, d = build(wp, dwell=1.5, t_arr=t_arr)
    elif name == 'far':
        wp = [(3.0, 0.6)] + [(45.0 + 2.0 * np.sin(i), 0.8) for i in range(6)]
        t, d = build(wp, dwell=1.5, t_arr=t_arr)
    elif name == 'gaps':
        t, d = build([(3.0, 0.6), (20.0, 0.8)], dwell=1.5, t_arr=t_arr)
        t2 = np.arange(t[-1], t[-1] + 20, 1 / FS)
        d = np.concatenate([d, np.full(len(t2), 20.0)])
        t = np.concatenate([t, t2])
    elif name == 'cold':
        wp = [(3.0, 0.6), (20.0, 0.8), (30.0, 0.6), (4.0, 0.6), (24.0, 0.6), (36.0, 0.6)]
        t, d = build(wp, dwell=1.5, t_arr=t_arr)
    else:
        raise SystemExit('unknown scene')
    return t, d


def scene_script(script, fs=FS):
    """按脚本生成手的位置：script = [(动作, ...)]，动作有
         ('absent', T)           手不在场 T 秒
         ('enter', d, T)         从场外移到 d cm，用时 T
         ('hold', d, T)          停在 d cm T 秒
         ('move', d, T)          用最小加加速度曲线移到 d cm，用时 T
    返回 t, d(t)（不在场时为 nan）。"""
    tt = []; dd = []; t = 0.0
    prev = None
    for seg in script:
        k = seg[0]
        if k == 'absent':
            T = seg[1]; n = int(T * fs)
            tt.append(t + np.arange(n) / fs); dd.append(np.full(n, np.nan)); prev = None
        else:
            _, d1, T = seg
            n = int(T * fs); u = np.arange(n) / fs / T
            d0 = 60.0 if prev is None else prev
            dd.append(d0 + (d1 - d0) * minjerk(u)); tt.append(t + np.arange(n) / fs)
            prev = d1
        t += n / fs
    return np.concatenate(tt), np.concatenate(dd)


RESYNC_SCRIPT = [('absent', 2.8), ('enter', 3.0, 0.5), ('hold', 3.0, 1.5), ('move', 20.0, 0.8), ('hold', 20.0, 2.0),
                 ('absent', 3.0), ('enter', 25.0, 0.5), ('hold', 25.0, 2.0), ('move', 5.0, 0.8), ('hold', 5.0, 1.5),
                 ('move', 30.0, 0.8), ('hold', 30.0, 2.0)]


def gen_q(t, d, p, a_cal=0.08, snr_far_db=30.0, C=-0.6 + 0.2j, body_rel=0.4, body_cm=28.0, seed=3, gaps_at=(),
          garbage=()):
    """garbage = [(t0, t1), ...]：这些时段 q 用"噪声/噪声"代替（模拟 TX 关闭时 RX1/RX2 是两个独立噪声）。"""
    lam = p.lam
    l0 = p.path_l2(p.x_cal_cm)
    l2 = np.array([p.path_l2(x) if np.isfinite(x) else 1e9 for x in d])
    amp = a_cal * (l0 / l2) ** 2
    E = amp * np.exp(-1j * 4 * np.pi * (l2 / 100.0) / lam)
    far = a_cal * (l0 / p.path_l2(45.0)) ** 2
    sigma = far * 10 ** (-snr_far_db / 20.0)
    rng = np.random.default_rng(seed)
    # 躯干回波：静止的人坐在 body_cm 处，呼吸让它的相位 ±0.6 rad、0.25 Hz 摆动
    B = (body_rel * a_cal * (l0 / p.path_l2(body_cm)) ** 2) * np.exp(1j * (0.6 * np.sin(2 * np.pi * 0.25 * t) - 2.1))
    q = C + E + B + sigma * (rng.standard_normal(len(t)) + 1j * rng.standard_normal(len(t)))
    for tg in gaps_at:
        k0 = int(tg * FS)
        q[k0:k0 + 12] = C + B[k0:k0 + 12] + 3.0 * sigma * (rng.standard_normal(12) + 1j * rng.standard_normal(12))   # 回波瞬时丢失 12 ms
    for (g0, g1) in garbage:
        m = (t >= g0) & (t < g1)
        n = (rng.standard_normal(m.sum()) + 1j * rng.standard_normal(m.sum()))
        d_ = (0.3 * rng.standard_normal(m.sum()) + 1j * 0.3 * rng.standard_normal(m.sum()))
        q[m] = n / d_
    truth_v = np.nan_to_num(np.gradient(np.nan_to_num(d), 1.0 / FS))
    return q.astype(np.complex64), truth_v, E, sigma


def run(name, verbose=True, cal_at=None, chunk=100, cold=False, gaps=False, snr_far_db=30.0,
        t_arr=3.3, body_cm=28.0, body_rel=0.4, label=None):
    cal_at = cal_at or (t_arr + 0.4, t_arr + 1.4)      # 校准窗落在第一个停驻点（3 cm）内
    p = Params()
    for k, v in OVR.items():
        setattr(p, k, v)
    tr = EchoTrackerCore(p)
    hook = None
    garbage = ()
    if name == 'resync':
        # TX 关闭 3 s（q 是噪声/噪声），其间 soft_reset 保留校准；重新进场后靠"幅度粗估选圈 + 绝对相位"回到正确位置
        t, d = scene_script(RESYNC_SCRIPT)
        garbage = ((7.8, 8.3),)              # TX 关（噪声/噪声）0.5 s，8.3 s TX 重开
        done = []

        def hook(tr, t_now):
            if t_now >= 8.3 and not done:
                tr.soft_reset(); done.append(1)
        gaps_at = ()
    else:
        t, d = scene(name, t_arr=t_arr)
        gaps_at = (7.3, 11.0, 15.6, 19.0) if gaps else ()
    q, tv, E, sigma = gen_q(t, d, p, snr_far_db=snr_far_db, gaps_at=gaps_at, body_cm=body_cm, body_rel=body_rel,
                            garbage=garbage)
    if cold:
        # 相对模式只能测"相对位移"：真值换成路径等效位移 l2(d)-l2(3cm)（速度指标对冷启动无意义）
        d = path_ref(np.nan_to_num(d, nan=3.0))
        tv = np.full(len(t), np.nan)
    # 校准：在 t∈cal_at 期间（手停在 3 cm）发校准请求
    cal_sent = cold
    xs = []; vs = []; st = []; fds = []; aa = []
    for n0 in range(0, len(t), chunk):
        qc = q[n0:n0 + chunk]
        if not cal_sent and t[n0] >= cal_at[0]:
            tr.request_cal(); cal_sent = True
        if hook:
            hook(tr, t[n0])
        o = tr.process(qc)
        xs.append(o['x']); vs.append(o['v']); st.append(o['st']); fds.append(o['fd']); aa.append(o['a'])
    x = np.concatenate(xs); v = np.concatenate(vs); s = np.concatenate(st); fd = np.concatenate(fds)
    a = np.concatenate(aa)
    ok = (s == 1) & np.isfinite(d) & np.isfinite(x)
    # 静止段（真值速度≈0 且持续）上的距离误差
    moving = np.abs(tv) > 1.0
    kern = np.ones(300) / 300
    mv = np.convolve(moving.astype(float), kern, 'same') > 0
    t_ref = 4.6 if name == 'resync' else t_arr + 3.0   # 第 2 个停驻点的后半段起算（保证停稳且过了校准窗）
    hold = ok & ~mv & (t > t_ref)
    # 速度误差：运动段，排除加加速度突变（折返点）附近 ±0.12 s
    acc = np.abs(np.gradient(tv, 1.0 / FS))
    spk = np.convolve((acc > 400.0).astype(float), np.ones(240) / 240, 'same') > 0
    vm = ok & moving & ~spk & (t > (4.8 if name == 'resync' else t_arr + 1.6))
    # 跟踪器约定"靠近为正"，与 d' 反号；速度是 50 ms 滑窗均值，等效于滞后 25 ms，对比时前移 25 个样本
    lag = 25
    vm2 = vm.copy(); vm2[:-lag] &= ok[lag:]
    verr = (-v[lag:][vm2[:-lag]]) - tv[:-lag][vm2[:-lag]]
    smooth = ok & ~spk & (t > (4.8 if name == 'resync' else t_arr + 1.6))
    res = {
        'name': name, 'cal': tr.cal_msg,
        'x_err_hold_rms': float(np.sqrt(np.mean((x[hold] - d[hold]) ** 2))) if hold.any() else float('nan'),
        'x_err_hold_max': float(np.max(np.abs(x[hold] - d[hold]))) if hold.any() else float('nan'),
        'x_err_move_rms': float(np.sqrt(np.mean((x[smooth] - d[smooth]) ** 2))) if smooth.any() else float('nan'),
        'v_err_rms': float(np.sqrt(np.mean(verr ** 2))) if len(verr) else float('nan'),
        'v_err_max': float(np.max(np.abs(verr))) if len(verr) else float('nan'),
        'v_err_mean': float(np.mean(verr)) if len(verr) else float('nan'),
        'detect_frac': float(np.mean(s[np.isfinite(d)] == 1)) if np.isfinite(d).any() else 0,
        'false_alarm': float(np.mean(s[~np.isfinite(d)] == 1)) if (~np.isfinite(d)).any() else 0,
        'state': s, 'x': x, 'v': v, 't': t, 'd': d, 'tv': tv, 'fd': fd, 'a': a, 'ok': ok,
    }
    if verbose:
        print('[%-8s] %s' % (label or name, res['cal']))
        segs = []
        k = 3000
        while k < len(t):
            if hold[k]:
                j = k
                while j < len(t) and hold[j]:
                    j += 1
                if j - k > 500:
                    segs.append('%dc:%+.2f' % (round(float(np.median(d[k:j]))), float(np.median(x[k:j] - d[k:j]))))
                k = j
            k += 1
        if segs:
            print('         各停驻点(距离cm:误差cm): ' + '  '.join(segs))
        print('         静止距离误差 rms %.3f cm (max %.3f) | 运动中距离误差 rms %.3f cm | 速度误差 rms %.2f cm/s (max %.2f, mean %+.2f) | 检出 %.0f%% 误报 %.1f%%' % (
            res['x_err_hold_rms'], res['x_err_hold_max'], res['x_err_move_rms'],
            res['v_err_rms'], res['v_err_max'], res['v_err_mean'], 100 * res['detect_frac'], 100 * res['false_alarm']))
    return res


if __name__ == '__main__':
    names = sys.argv[1:] or ['rest', 'sine', 'tri', 'steps', 'far', 'gaps', 'cold', 'badstart', 'resync']
    for nm in names:
        if nm == 'cold':
            run(nm, cold=True)
        elif nm == 'gaps':
            run(nm, gaps=True)
        elif nm == 'far':
            run(nm, snr_far_db=20.0)
        elif nm == 'badstart':                 # 预热期手就在场：检验"最静块快照"能否救回干净杂波图
            run('rest', t_arr=2.0, label='bad-rest')
            run('gaps', gaps=True, t_arr=2.0, label='bad-gaps')
        elif nm == 'resync':
            run(nm, body_cm=80.0)
        else:
            run(nm)
