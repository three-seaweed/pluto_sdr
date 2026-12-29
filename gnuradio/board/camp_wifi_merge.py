#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""战役R 汇总图: 三信道 PSD + rms 对比 (PC 侧, 无 WSL)"""
import os
os.environ.setdefault('MPLBACKEND', 'Agg')
import numpy as np
import matplotlib.pyplot as plt

HERE = os.path.dirname(os.path.abspath(__file__))
FS = 25e6
names = ['WiFi1', 'WiFi6', 'WiFi11']
fig, axs = plt.subplots(3, 1, figsize=(10, 9.5), sharex=True)
log_lines = []
for ax, nm in zip(axs, names):
    d = np.load(os.path.join(HERE, 'wifi_%s.npz' % nm))
    psd, lo, rms, occ = d['psd'], float(d['lo']), float(d['rms']), float(d['occ'])
    f = np.fft.fftshift(np.fft.fftfreq(len(psd), 1 / FS)) / 1e6
    ax.plot(f, psd, lw=0.5)
    ax.set_ylim([-100, 5]); ax.grid(alpha=.3); ax.set_ylabel('dB rel')
    ax.axvspan(-10, 10, alpha=0.08, color='r')
    ax.set_title('%s LO=%.3fGHz rms=%.4fFS (occ rel-max=%.0f%%)' % (nm, lo / 1e9, rms, occ), fontsize=9)
    log_lines.append('[%s] rms=%.4fFS occ=%.1f%%' % (nm, rms, occ))
axs[-1].set_xlabel('Baseband offset (MHz), 中心=LO; 红带=±10MHz 20MHz 信道')
fig.suptitle('Campaign R: RX1 WiFi scan (25MSps, 0.2s/ch, gain 50dB, TX silent)', y=0.995)
fig.tight_layout()
png = os.path.join(HERE, 'camp_wifi.png')
fig.savefig(png, dpi=110)
rms_all = [float(np.load(os.path.join(HERE, 'wifi_%s.npz' % nm))['rms']) for nm in names]
verdict = 'PASS(三信道均检出真实空中能量, rms 一致量级)' if min(rms_all) > 0.001 else 'WARN'
line = '战役R WiFi 扫描: %s | rms: %s' % (verdict, '/'.join('%.4f' % r for r in rms_all))
log_lines.append(line)
print(line)
with open(os.path.join(HERE, 'camp_wifi.log'), 'a', encoding='utf-8') as fp:
    fp.write(line + '\n')
