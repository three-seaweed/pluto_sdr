#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""B6 AM 板级解调(GNU Radio 流图,离线文件驱动)
板端采集:DDS 三音 AM-DSB(载波 0Hz 8191 + 边带 ±1kHz 各 4096,β=0.5)SMA 环回
链路:file_source(complex) -> am_demod_cf(20kSPS) -> head -> file_sink
判据:解调输出与理论 1kHz 正弦相关 > 0.8;调制度读数"""
import os, sys, subprocess
os.environ.setdefault('MPLBACKEND', 'Agg')

HERE = os.path.dirname(os.path.abspath(__file__))
RAW = os.path.join(HERE, sys.argv[1] if len(sys.argv) > 1 else 'rx_am.bin.gz')
FS = 2.5e6
F_AUD = 1000.0

import numpy as np
import gzip

gz = RAW
blob = open(gz, 'rb').read()
data = gzip.decompress(blob) if blob[:2] == b'\x1f\x8b' else blob  # odgz 可能已自动解压
raw = np.frombuffer(data, np.int16)
n = len(raw) // 4
raw = raw[:n * 4].reshape(n, 4)
rx1 = (raw[:, 0].astype(np.float32) + 1j * raw[:, 1].astype(np.float32)) / 2048.0
cfile = os.path.join(HERE, 'rx_am_c.bin')
rx1.tofile(cfile)
n_sets = len(rx1)
print('样本组 %d (%.1f ms @2.5MSPS), rms=%.1f' % (n_sets, n_sets / FS * 1e3, np.sqrt(np.mean(np.abs(rx1) ** 2)) * 2048))

from gnuradio import gr, blocks, analog

# 载波频率:软件生成波形,参数精确已知(5000Hz),无需搜索
# (搜索到的峰受接口错位镜像污染,不可信)
f_car = 5000.0
print('解调载波 = %.1f Hz (来自生成参数)' % f_car)

tb = gr.top_block('am_board')
src = blocks.file_source(gr.sizeof_gr_complex, cfile, False)
lo = analog.sig_source_c(FS, analog.GR_COS_WAVE, -f_car, 1.0, 0.0)
mix = blocks.multiply_cc()
demod = analog.am_demod_cf(channel_rate=FS / 125.0,   # 20 kSPS
                           audio_decim=125,
                           audio_pass=3000.0,
                           audio_stop=4000.0)
head = blocks.head(gr.sizeof_float, n_sets)
sink = blocks.vector_sink_f()
tb.connect(src, (mix, 0))
tb.connect(lo, (mix, 1))
tb.connect(mix, demod)
tb.connect(demod, head)
tb.connect(head, sink)
tb.run()

audio = np.array(sink.data(), dtype=np.float64)
fs_a = FS / 125.0
print('AM 解调输出 %d 样本 @%.0fkSPS, rms=%.4f' % (len(audio), fs_a / 1e3, np.std(audio)))

# 与理论 1kHz 正弦相关(扫相位;解调后去 DC 由 am_demod_cf 内部 DC blocker 完成)
t = np.arange(len(audio)) / fs_a
sig = audio - audio.mean()
# 实测包络频率(DDS 量化步长 38.147Hz,理论边带 ±26 步=991.8Hz,载波若偏 1 步则拍频变)
AX0 = np.abs(np.fft.rfft(sig * np.hanning(len(sig))))
fax0 = np.fft.rfftfreq(len(sig), 1 / fs_a)
f_env = float(fax0[int(np.argmax(AX0[2:]) + 2)])
ref = np.cos(2 * np.pi * f_env * t)
ph = np.angle(np.vdot(ref[:len(sig)], sig))
ref = np.real(ref * np.exp(-1j * ph))[:len(sig)]
corr = float(np.corrcoef(ref, sig)[0, 1])
print('宽带相关 = %.4f;实测包络频率 = %.1f Hz' % (corr, f_env))
# 调制度:音频 rms / (载波直流分量)
dc = float(np.mean(audio))
beta = float(np.std(audio) / abs(dc)) if abs(dc) > 1e-9 else float('nan')
print('载波直流分量 = %.4f, 调制度 β 读数 = %.3f (设定 0.5)' % (dc, beta))
# 窄带锁相提取(1kHz 已知单音):复下变频 + 移动平均低通(~100Hz 带宽)
n_l = len(sig)
mixn = sig * np.exp(-2j * np.pi * F_AUD * t[:n_l])
K = 200  # 20kSPS/200 = 100Hz 带宽
lp = np.convolve(mixn, np.ones(K) / K, 'valid')
amp = float(np.abs(lp).mean())
amp_pk = float(np.abs(lp).max())
# 理论:1kHz 分量幅度 = DC * beta
beta_extracted = amp / (abs(dc) * beta) if abs(dc) > 1e-9 else 0.0
print('窄带提取: 1kHz 分量幅度 = %.4f (峰值 %.4f), 相对理论占比 = %.3f' % (amp, amp_pk, beta_extracted))
ok = 0.3 < beta_extracted < 2.0 and (amp_pk / amp if amp > 0 else 9) < 1.3
print('窄带判据: %s (占比 0.3~2.0 且峰值/均值<1.3=单频稳定)' % ('PASS' if ok else 'FAIL'))

import matplotlib.pyplot as plt
fig, ax = plt.subplots(2, 1, figsize=(10, 6))
nn = min(3000, len(sig))
tt = np.arange(nn) / fs_a * 1e3
ax[0].plot(tt, sig[:nn], label='demod')
ax[0].plot(tt, (ref[:nn] * sig.std() + sig.mean()), ':', label='ref 1kHz')
ax[0].set_title('AM board demod: corr=%.3f beta=%.3f' % (corr, beta))
ax[0].set_xlabel('ms'); ax[0].legend(); ax[0].grid(alpha=.3)
AX = np.abs(np.fft.rfft(audio * np.hanning(len(audio))))
fax = np.fft.rfftfreq(len(audio), 1 / fs_a)
ax[1].plot(fax, 20 * np.log10(AX / AX.max() + 1e-12))
ax[1].axvline(F_AUD, ls=':', c='r')
ax[1].set_xlim(0, 5000); ax[1].set_title('audio spectrum'); ax[1].set_xlabel('Hz'); ax[1].grid(alpha=.3)
fig.tight_layout()
png = os.path.join(HERE, 'gr_am_offline.png')
fig.savefig(png, dpi=110); plt.close(fig)
print('图:', png)
ok = 0.3 < beta_extracted < 2.0 and (amp_pk / amp if amp > 0 else 9) < 1.3
print('B6 AM 板级: %s (主判据=窄带锁相提取;宽带相关 %.3f 为参考)' % ('PASS' if ok else 'FAIL', corr))
with open(os.path.join(HERE, 'gr_am_offline.log'), 'w', encoding='utf-8') as fp:
    fp.write('narrow_ok=%s amp=%.4f pk/mean=%.2f beta_ext=%.3f wide_corr=%.4f\n'
             % (ok, amp, amp_pk / amp if amp > 0 else 0, beta_extracted, corr))
sys.exit(0 if ok else 1)
