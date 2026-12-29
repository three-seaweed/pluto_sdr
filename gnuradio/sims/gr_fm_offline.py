#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""B7 FM 板级解调(GNU Radio 流图,离线文件驱动)
板端:python 生成 FM(25kHz dev, 1kHz 音, 40ms 循环)writedev 循环发,SMA 环回采集
链路:file_source -> quadrature_demod_cf(15.915) -> fir decim125 LPF -> head -> sink
判据:窄带锁相提取 1kHz(接口错位容限内),宽带相关为参考"""
import os, sys, gzip
os.environ.setdefault('MPLBACKEND', 'Agg')
import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
FS = 2.5e6
DEV = 25000.0
F_AUD = 1000.0

blob = open(os.path.join(HERE, sys.argv[1] if len(sys.argv) > 1 else 'rx_fm.bin.gz'), 'rb').read()
data = gzip.decompress(blob) if blob[:2] == b'\x1f\x8b' else blob
raw = np.frombuffer(data, np.int16)
n = len(raw) // 4
raw = raw[:n * 4].reshape(n, 4)
rx1 = (raw[:, 0].astype(np.float32) + 1j * raw[:, 1].astype(np.float32)) / 2048.0
rx1.tofile(os.path.join(HERE, 'rx_fm_c.bin'))
rms_iq = float(np.sqrt(np.mean(np.abs(rx1) ** 2)) * 2048)
print('样本组 %d (%.1f ms), IQ rms=%.1f' % (len(rx1), len(rx1) / FS * 1e3, rms_iq))

from gnuradio import gr, blocks, analog, filter as grfilter
from gnuradio.fft import window

tb = gr.top_block('fm_board')
src = blocks.file_source(gr.sizeof_gr_complex, os.path.join(HERE, 'rx_fm_c.bin'), False)
sens = FS / (2 * np.pi * DEV)
demod = analog.quadrature_demod_cf(sens)
dec = grfilter.fir_filter_fff(125, grfilter.firdes.low_pass(1.0, FS, 3500.0, 1500.0, window.win_type.WIN_HAMMING))
head = blocks.head(gr.sizeof_float, len(rx1) // 125)
sink = blocks.vector_sink_f()
tb.connect(src, demod)
tb.connect(demod, dec)
tb.connect(dec, head)
tb.connect(head, sink)
tb.run()

audio = np.array(sink.data(), dtype=np.float64)
fs_a = FS / 125.0
sig = audio - audio.mean()
print('FM 解调输出 %d 样本 @%.0fkSPS, rms=%.4f' % (len(audio), fs_a / 1e3, np.std(audio)))

t = np.arange(len(audio)) / fs_a
AX0 = np.abs(np.fft.rfft(sig * np.hanning(len(sig))))
fax0 = np.fft.rfftfreq(len(sig), 1 / fs_a)
f_env = float(fax0[int(np.argmax(AX0[2:]) + 2)])
ref = np.cos(2 * np.pi * f_env * t)
ph = np.angle(np.vdot(ref[:len(sig)], sig))
ref = np.real(ref * np.exp(-1j * ph))[:len(sig)]
corr = float(np.corrcoef(ref, sig)[0, 1])
print('实测音频频率 = %.1f Hz (生成 1000);宽带相关 = %.4f' % (f_env, corr))

# 窄带锁相提取(1kHz 已知单音)
mixn = sig * np.exp(-2j * np.pi * F_AUD * t)
K = 200
lp = np.convolve(mixn, np.ones(K) / K, 'valid')
amp = float(np.abs(lp).mean())
amp_pk = float(np.abs(lp).max())
# 理论:FM 解调输出音频幅度 = sens * 2*pi*dev/fs * 1 = 1.0(单位化 sig)
ratio = amp_pk / amp if amp > 0 else 9
print('窄带提取: 1kHz 分量幅度 = %.4f (峰值 %.4f, 峰/均 = %.2f)' % (amp, amp_pk, ratio))
ok = amp > 0.05 and ratio < 1.4
print('窄带判据: %s' % ('PASS' if ok else 'FAIL'))

import matplotlib.pyplot as plt
fig, ax = plt.subplots(2, 1, figsize=(10, 6))
nn = min(3000, len(sig))
tt = np.arange(nn) / fs_a * 1e3
ax[0].plot(tt, sig[:nn])
ax[0].plot(tt, (ref[:nn] * sig.std()), ':')
ax[0].set_title('FM board demod: wide_corr=%.3f' % corr)
ax[0].set_xlabel('ms'); ax[0].grid(alpha=.3)
AX = np.abs(np.fft.rfft(sig * np.hanning(len(sig))))
fax = np.fft.rfftfreq(len(sig), 1 / fs_a)
ax[1].plot(fax, 20 * np.log10(AX / AX.max() + 1e-12))
ax[1].axvline(F_AUD, ls=':', c='r')
ax[1].set_xlim(0, 5000); ax[1].set_title('audio spectrum'); ax[1].set_xlabel('Hz'); ax[1].grid(alpha=.3)
fig.tight_layout()
png = os.path.join(HERE, 'gr_fm_offline.png')
fig.savefig(png, dpi=110); plt.close(fig)
print('图:', png)
print('B7 FM 板级: %s (主判据=窄带锁相提取;宽带相关 %.3f 为参考)' % ('PASS' if ok else 'FAIL', corr))
with open(os.path.join(HERE, 'gr_fm_offline.log'), 'w', encoding='utf-8') as fp:
    fp.write('narrow_ok=%s amp=%.4f pk/mean=%.2f wide_corr=%.4f f_env=%.1f\n'
             % (ok, amp, ratio, corr, f_env))
sys.exit(0 if ok else 1)
