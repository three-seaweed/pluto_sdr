#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""G3 环境自检 —— WSL GNU Radio 调制解调/频偏测量所需块与依赖全量检查。
出口判据：全部 PASS（任一 FAIL 退出码 1）。"""
import os, sys, importlib

HERE = os.path.dirname(os.path.abspath(__file__))

def main():
    results = []   # (名称, ok, 详情)

    def check(name, fn):
        try:
            detail = fn()
            results.append((name, True, detail))
        except Exception as e:
            results.append((name, False, repr(e)))

    # 1. GNU Radio 本体
    def _gr():
        import gnuradio
        from gnuradio import gr
        return "gnuradio %s" % gr.version()
    check("GNU Radio 本体", _gr)

    # 2. 调制解调块（gr-analog）
    def _analog_blocks():
        from gnuradio import analog
        need = ['am_demod_cf', 'frequency_modulator_fc', 'quadrature_demod_cf',
                'pll_freqdet_cf', 'wfm_tx', 'wfm_rcv', 'nbfm_tx', 'nbfm_rx',
                'sig_source_c', 'sig_source_f', 'noise_source_c']
        missing = [n for n in need if not hasattr(analog, n)]
        if missing:
            raise RuntimeError("缺块: %s" % missing)
        # 实例化冒烟测试
        fs = 250e3
        analog.frequency_modulator_fc(0.628)
        analog.quadrature_demod_cf(1.59)
        analog.am_demod_cf(fs, 1, 5e3, 7.5e3)
        analog.pll_freqdet_cf(2 * 3.14159 / 100, -0.1, 0.1)
        return "10 块齐全 + 实例化冒烟 OK"
    check("analog 调制解调块", _analog_blocks)

    # 3. gr-iio 实时流块（板端联网后用）
    def _griio():
        from gnuradio import iio
        need = ['fmcomms2_source_fc32', 'fmcomms2_sink_fc32', 'device_source', 'device_sink']
        missing = [n for n in need if not hasattr(iio, n)]
        if missing:
            raise RuntimeError("缺块: %s" % missing)
        return "fmcomms2 source/sink 可用（URI ip: 待板端联网后实测）"
    check("gr-iio 实时流块", _griio)

    # 4. 底层块
    def _blocks():
        from gnuradio import blocks, filter as grfilter
        from gnuradio.fft import window
        fs = 250e3
        blocks.moving_average_ff(100, 0.01)
        blocks.complex_to_mag(1)
        grfilter.dc_blocker_ff(1024)
        grfilter.firdes.low_pass(1, fs, 5e3, 2.5e3, window.WIN_HAMMING)
        return "blocks/filter 冒烟 OK（window 枚举在 gnuradio.fft.window）"
    check("blocks/filter 底层块", _blocks)

    # 5. 数值与绘图
    def _numpy():
        import numpy
        import scipy.signal
        return "numpy %s / scipy %s" % (numpy.__version__, scipy.__version__)
    check("numpy/scipy", _numpy)

    def _mpl():
        os.environ.setdefault('MPLBACKEND', 'Agg')
        import matplotlib
        matplotlib.use('Agg')
        import matplotlib.pyplot as plt
        import io
        buf = io.BytesIO()
        plt.figure(); plt.plot([1, 2]); plt.savefig(buf, format='png'); plt.close()
        return "matplotlib %s 无头渲染 OK" % matplotlib.__version__
    check("matplotlib(Agg)", _mpl)

    # 6. 文件 IO 往来（复数 float32 往返一致性）
    def _fileio():
        import numpy as np
        p = os.path.join(HERE, '_envcheck_tmp.cf32')
        x = (np.arange(8) + 1j * np.arange(8)).astype(np.complex64)
        x.tofile(p)
        y = np.fromfile(p, dtype=np.complex64)
        os.remove(p)
        assert np.allclose(x, y), "往返不一致"
        return "complex64 文件往返 OK"
    check("IQ 文件往返", _fileio)

    # 汇总
    n_fail = sum(1 for _, ok, _ in results if not ok)
    print("=" * 60)
    for name, ok, detail in results:
        print("[%s] %-22s %s" % ('PASS' if ok else 'FAIL', name, detail))
    print("=" * 60)
    print("G3 环境自检: %d 项, %d FAIL" % (len(results), n_fail))
    return 1 if n_fail else 0

if __name__ == '__main__':
    sys.exit(main())
