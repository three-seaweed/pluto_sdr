#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""gr_ws 环境冒烟测试 —— 离线 GNU Radio flowgraph + 工作区可写检查（不碰板卡）。
用法: python3 sims/env_smoke.py
判据: GR 版本可读 + flowgraph 跑通且输出正确 + data/figs 可写 → 全 PASS 退出码 0。"""
import os
import sys

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def main():
    ok = True

    # 1. GNU Radio 本体
    from gnuradio import gr, analog, blocks
    from gnuradio import filter as grfilter
    from gnuradio.fft import window
    ver = gr.version()
    print("[1] GNU Radio version = %s" % ver)

    # 2. 最小闭环 flowgraph：1kHz 复正弦 100kSPS 取 8192 样本，幅度核对
    fs = 100e3
    tb = gr.top_block("smoke")
    sig = analog.sig_source_c(fs, analog.GR_COS_WAVE, 1e3, 0.5, 0)
    head = blocks.head(gr.sizeof_gr_complex, 8192)
    vsnk = blocks.vector_sink_c()
    tb.connect(sig, head, vsnk)
    tb.run()
    data = vsnk.data()
    amp = max(abs(c) for c in data[:64])
    if len(data) == 8192 and abs(amp - 0.5) < 1e-3:
        print("[2] flowgraph OK: 8192 samples, peak amp %.4f" % amp)
    else:
        print("[2] FAIL: n=%d amp=%.4f" % (len(data), amp))
        ok = False

    # 3. data/ figs/ 可写
    for sub in ("data", "figs"):
        p = os.path.join(HERE, sub, ".smoke_probe")
        try:
            with open(p, "w") as f:
                f.write("ok")
            os.remove(p)
            print("[3] %s/ writable OK" % sub)
        except Exception as e:
            print("[3] %s/ FAIL: %r" % (sub, e))
            ok = False

    # 4. 路径映射回显（中文路径在 WSL 侧是否原样可达）
    print("[4] workspace (WSL view) = %s" % HERE)

    print("SMOKE: %s" % ("PASS" if ok else "FAIL"))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
