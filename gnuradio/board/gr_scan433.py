#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""STEP7-A: 433MHz 天线近场频谱占用扫描 — RX only, 全程零发射
顺序: TX 先静音(-89.75dB, 顺带清掉待机 LO 泄漏) -> RX LO 逐点步进(每点等 QEC 后
     采 dwell 秒) -> Hann FFT -> 拼接 max-hold 谱(每步中心 ±30kHz LO 泄漏遮蔽)
     -> 推荐空点: 433.05-434.79 MHz 微功率免许可带(52号公告)内, RF(=LO+100kHz)
       ±50kHz 峰值最接近噪声底者
输出: scan433.png(拼接谱+瀑布) / scan433.log; 末尾打印建议的 TX 命令
"""
import argparse, os, sys, time
os.environ.setdefault('MPLBACKEND', 'Agg')
import numpy as np
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from gr_tone439 import IIO, capture, FS, log

TUNE_WAIT = 1.0        # 每次换 LO 后等校准(准则 §7.2)
CENTER_MASK = 30e3     # 每步 LO 泄漏遮蔽 ±30kHz

def main():
    ap = argparse.ArgumentParser(description='STEP7-A 433 天线频谱占用扫描(RX only)')
    ap.add_argument('--uri', default='172.28.48.1')
    ap.add_argument('--port', type=int, default=30431)
    ap.add_argument('--start', type=float, default=425e6)
    ap.add_argument('--stop', type=float, default=445e6)
    ap.add_argument('--step', type=float, default=1e6)
    ap.add_argument('--dwell', type=float, default=0.15)
    ap.add_argument('--gain', type=float, default=40.0)
    args = ap.parse_args()

    iio = IIO(args.uri, args.port)
    phy = iio.find_dev('ad9361-phy')
    ch_tx1 = iio.chan(phy, 'voltage0', True)
    ch_tx2 = iio.chan(phy, 'voltage1', True)
    iio.wr(ch_tx1, 'hardwaregain', -89.75, 'db')
    iio.wr(ch_tx2, 'hardwaregain', -89.75, 'db')
    log('TX1/TX2 已静音 -89.75dB — 本扫描全程零发射(读回 %.2f/%.2f)' % (
        float(iio.rd(ch_tx1, 'hardwaregain').split()[0]),
        float(iio.rd(ch_tx2, 'hardwaregain').split()[0])))
    ch_rx0 = iio.chan(phy, 'voltage0', False)
    iio.wr(ch_rx0, 'sampling_frequency', FS, 'll')
    time.sleep(1.0)
    log('sampling_frequency 读回 %s' % iio.rd(ch_rx0, 'sampling_frequency'))
    iio.wr(ch_rx0, 'gain_control_mode', 'manual', 'str')
    iio.wr(ch_rx0, 'hardwaregain', args.gain, 'db')
    ch_rxlo = iio.chan(phy, 'altvoltage0', True)   # RX_LO 也是 output 通道(sysfs out_ 前缀)

    freqs = np.arange(args.start, args.stop + args.step / 2, args.step)
    n_per = int(args.dwell * FS)
    bin_hz = FS / n_per
    rows_db, rows_f, rows_rssi = [], [], []
    for f in freqs:
        try:
            iio.wr(ch_rxlo, 'frequency', int(f), 'll')
            time.sleep(TUNE_WAIT)
            rb = int(iio.rd(ch_rxlo, 'frequency'))
            if abs(rb - f) > 1000:
                log('WARN: step %.2f MHz LO 读回 %d' % (f / 1e6, rb))
            x = capture(iio, n_per)
            X = np.abs(np.fft.fft(np.hanning(len(x)) * x.astype(np.complex128)))
            rows_db.append(20 * np.log10(np.fft.fftshift(X) + 1e-9))  # shift 后才是 DC 居中
            rows_f.append(f)
            rows_rssi.append(iio.rd(ch_rx0, 'rssi'))
            log('%7.2f MHz ok (RSSI=%s)' % (f / 1e6, rows_rssi[-1]))
        except Exception as e:
            log('%7.2f MHz FAIL: %s' % (f / 1e6, e))
    ok_idx = [i for i, v in enumerate(rows_db) if v is not None]
    assert ok_idx, '全部步进失败'
    log('扫描完成: %d/%d 步有效' % (len(ok_idx), len(freqs)))

    # ---- 拼接(每步贡献中心 ±step/2, 末步让出右沿) ----
    loc = (np.arange(n_per) - n_per / 2) * bin_hz
    gf, gd = [], []
    for i in ok_idx:
        m = (loc >= -args.step / 2) & (loc < args.step / 2)
        sel = np.where(m)[0]
        gf.append(rows_f[i] + loc[sel])
        gd.append(rows_db[i][sel])
    gf = np.concatenate(gf); gd = np.concatenate(gd)
    o = np.argsort(gf); gf, gd = gf[o], gd[o]
    # LO 泄漏遮蔽 + 噪声底
    valid = np.ones(len(gd), bool)
    for f in np.array(rows_f)[ok_idx]:
        valid &= np.abs(gf - f) > CENTER_MASK
    floor = float(np.median(gd[valid]))
    log('全带噪声底(中位, 遮蔽各步 LO 泄漏) = %.1f dB' % floor)

    # ---- 通道化占用检测: 3kHz 通道功率, 噪声参考=通道中位, +6dB 判占用 ----
    # bin 级 run 检测不可行(合成自检教训): Hann 窗 ±2bin 处为零点, 压 bin 中心的 CW
    # 峰 above-thr 支撑被打碎成 1-3bin, 任何 run 宽度门槛都会漏; 通道平均无此问题
    lin = 10 ** (gd / 10)
    kch = max(1, int(round(3000.0 / bin_hz)))
    ncut = (len(gd) // kch) * kch
    P = lin[:ncut].reshape(-1, kch).mean(axis=1)
    fch = gf[:ncut].reshape(-1, kch).mean(axis=1)
    V = valid[:ncut].reshape(-1, kch).all(axis=1)     # 含 LO 盲区 bin 的通道剔除
    ref_c = float(np.median(P[V]))
    log('通道化 %.0fHz: 噪声通道参考 %.1f dB (bin 级中位 %.1f dB)'
        % (kch * bin_hz, 10 * np.log10(ref_c), floor))
    occ_ch = (P > ref_c * 10 ** 0.6) & V
    seg = []
    i = 0
    while i < len(P):
        if occ_ch[i]:
            j = i
            while j < len(P) and occ_ch[j]:
                j += 1
            seg.append((float(fch[i:j].mean()), float(P[i:j].max() / ref_c),
                        (j - i) * kch * bin_hz))
            i = j
        else:
            i += 1
    if seg:
        log('检测到 %d 个占用段(通道 +6dB):' % len(seg))
        for fq, r, bw in sorted(seg, key=lambda t: -t[1])[:12]:
            log('   %.3f MHz  +%.1f dB  宽~%.0fkHz' % (fq / 1e6, 10 * np.log10(r), bw / 1e3))
    else:
        log('未检测到占用段(433 天线口径内, 425-445 MHz 频谱干净)')
    log('注: 各步进中心 ±30kHz 为 LO 泄漏盲区(恰压在 1MHz 整数点上的信号看不到)')

    # ---- 空点推荐: 占用度 = ±50kHz 内通道均值 / 噪声通道参考 ----
    def occ_at(fq, half=50e3):
        j = np.abs(fch - fq) < half
        j &= V
        if not j.any():
            return None
        return 10 * np.log10(float(P[j].mean()) / ref_c)
    lo_c = np.arange(433.15e6, 434.65e6 + 1e3, 100e3)   # RF=LO+100k 仍在带内
    cands = []
    for lo in lo_c:
        o1, o2 = occ_at(lo), occ_at(lo + 100e3)         # LO 泄漏点与 RF 载波点都要干净
        if o1 is None or o2 is None:
            continue
        cands.append((max(o1, o2), lo, o1, o2))
    cands.sort()
    if cands:
        _, lo0, o1, o2 = cands[0]
        log('推荐: TX LO = %.2f MHz, RF 载波 = %.2f MHz (免许可带内)' % (lo0 / 1e6, (lo0 + 100e3) / 1e6))
        log('占用度: LO 点 %.2f dB / RF 点 %.2f dB (判据 <1.0dB 干净)' % (o1, o2))
        log('结论: %s' % ('推荐点干净, 可发射' if max(o1, o2) < 1.0
                          else '带内无完全干净点, 取相对最空点(谨慎, 复扫确认)'))
        log('命令: python3 gr_tone439.py --air --confirm --freq %d --hold 8' % int(lo0))
        log('备选(占用度升序): ' + ', '.join('%.2fMHz(%.1fdB)' % (lo / 1e6, o) for o, lo, _, _ in cands[:5]))

    # ---- 图 ----
    try:
        import matplotlib.pyplot as plt
        plt.rcParams['font.sans-serif'] = ['Noto Sans CJK SC', 'WenQuanYi Micro Hei', 'SimHei', 'DejaVu Sans']
        plt.rcParams['axes.unicode_minus'] = False
        from matplotlib.patches import Rectangle
        fig, ax = plt.subplots(2, 1, figsize=(11, 7))
        ax[0].plot(gf / 1e6, gd, lw=0.4)
        ax[0].axhline(floor, ls=':', c='g', label='floor %.1fdB' % floor)
        for fq, r, bw in seg[:12]:
            ax[0].axvline(fq / 1e6, c='r', ls='--', lw=.8)
        ax[0].add_patch(Rectangle((433.05, ax[0].get_ylim()[0]), 1.74,
                                  ax[0].get_ylim()[1] - ax[0].get_ylim()[0],
                                  color='orange', alpha=.15, label='433.05-434.79 免许可'))
        if cands:
            ax[0].axvline((lo0 + 100e3) / 1e6, c='m', ls='--', label='推荐 RF %.2f' % ((lo0 + 100e3) / 1e6))
        for f in np.array(rows_f)[ok_idx]:
            ax[0].axvline(f / 1e6, c='gray', ls=':', lw=.3, alpha=.5)
        ax[0].set_xlabel('MHz'); ax[0].set_ylabel('dB (相对)')
        ax[0].set_title('STEP7-A 433天线占用扫描 %.0f-%.0f MHz (gain %.0fdB, TX静音)'
                        % (args.start / 1e6, args.stop / 1e6, args.gain))
        ax[0].legend(fontsize=8); ax[0].grid(alpha=.3)
        wmat = np.vstack([rows_db[i] for i in ok_idx])
        ax[1].imshow(wmat, aspect='auto', origin='lower',
                     extent=[-FS / 2e6, FS / 2e6, 0, max(len(ok_idx) - 1, 1)])
        ax[1].set_yticks(range(len(ok_idx)))
        ax[1].set_yticklabels(['%.1f' % (rows_f[i] / 1e6) for i in ok_idx], fontsize=7)
        ax[1].set_xlabel('每步局部频率偏移 (MHz)')
        ax[1].set_title('瀑布(纵轴=RX LO MHz)')
        fig.tight_layout()
        png = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'scan433.png')
        fig.savefig(png, dpi=110); plt.close(fig)
        log('图: %s' % png)
    except Exception as e:
        log('绘图跳过: %s' % e)

    with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), 'scan433.log'),
              'w', encoding='utf-8') as fp:
        fp.write('\n'.join(_LOG) + '\n')
    return 0

_LOG = []
def log(s=''):
    print(s, flush=True)
    _LOG.append(str(s))

if __name__ == '__main__':
    sys.exit(main())
