# gr_ws — WSL GNU Radio 设计工作区

> 建立：2026-12-04。
> 前置阶段（STEP4 Linux IIO 基线 → STEP6/7 网口打通 + GNU Radio 联调验证）已全部 PASS，
> 产物归档于 `test_ws/`（含 `test_ws/gr/` 验证期脚本）与根目录各计划文档。
> 本目录承接其后的 **GNU Radio 设计阶段**：脚本、数据、图一律落在本目录，
> **不回写 `test_ws/`**，两边互不引用产物。

## 1. 目录约定

| 子目录 | 用途 |
|---|---|
| `sims/` | 纯 WSL 仿真 flowgraph（无板卡、file/vector 闭环） |
| `board/` | 板卡联调脚本（经 iiod 网络上下文，涉及 RF 发射需先读 §4） |
| `data/` | 输出数据（cf32/f32/bin，大文件不入 git） |
| `figs/` | 图（png） |

## 2. 环境（2026-12-04 实测）

- WSL2 默认发行版 **Ubuntu**；Python **3.12.3**；GNU Radio **3.10.9.2**
  （`gr-analog/blocks/filter/fft/iio` 齐全，gr-iio `fmcomms2_source_fc32`/`fmcomms2_sink_fc32` 可用）。
- 路径映射（2026-12-04 起工程根为 `C:\Users\me\seme5\SDR\zynq`，已移出 `科研` 目录）：
  - Windows 侧：`C:\Users\me\seme5\SDR\zynq\gr_ws`
  - WSL 侧：`/mnt/c/Users/me/seme5/SDR/zynq/gr_ws`
- 环境自检脚本：`sims/env_smoke.py`（离线 flowgraph + 目录可写检查）。
  旧版全量依赖检查在 `test_ws/gr/gr_env_check.py`，需要时可参照重写一份到本目录。

## 3. 板卡连接链（STEP6 已打通，固定口径）

```
WSL GNU Radio ── ip:172.28.48.1:30431 ──▶ Windows portproxy ──▶ 板 iiod (192.168.2.10:30431)
```

- 板端：fixed-link 千兆（绕过 MDIO），PC↔板实测 ~470 Mbps，IIO 网络上下文可枚举 5 设备
  （ad9361-phy / cf-ad9361-lpc / cf-ad9361-dds-core-lpc 等）。
- **portproxy 需管理员 PowerShell 建立，Windows 重启后需重建**：
  ```
  netsh interface portproxy add v4tov4 listenport=30431 listenaddress=0.0.0.0 connectport=30431 connectaddress=192.168.2.10
  ```
- WSL 内 URI 的第一段是 **Windows 侧 WSL 网关 IP**（2026-12-04 实测 `172.28.48.1`），
  该 IP 重启后可能漂移——重建 portproxy 后先在 WSL 里 `ip route show default` 查网关再填 URI。
- gr-iio 用法（沿用 STEP6 验证过的写法）：
  ```python
  URI = 'ip:172.28.48.1:30431'
  src  = iio.fmcomms2_source_fc32(URI, [True, False], BUF)   # RX1
  sink = iio.fmcomms2_sink_fc32(URI, [True, False], BUF, False)  # TX1, cyclic=False
  ```
- 排障参考：`test_ws/gr/probe_iiod.py`（libiio ctypes 直连探测，判据：3 IIO 设备齐全）。

## 4. 安全口径（不变，引用根目录准则）

- 发射合规：根目录《TX发射_频段合规与干扰防控准则.md》（R1–R10，433MHz 受控实验带宽、
  EIRP≤10dBm、会前占用扫、会后台账）。
- 默认 TX 三重静默（STEP4 固化）：DDS 8×`altvoltage*.raw=0`、TX hardwaregain −89.75dB、
  TX LO `powerdown=1`；联调前读回验证，联调后恢复静默。
- 实验安全口径：**TX −40dB / RX 40dB manual**；每次发射填会话记录单
  （模板：`test_ws/STEP7_TX会话记录单.md`）。

## 5. 与前序结论的接口（设计时直接引用，勿重复推导）

- AD9361 数字接口：ADI tune 不可用（物理定案），靠 DT `adi,rx-data-delay=<7>` 固化——
  **不要在本目录再动设备树调参**，那是 STEP6 的结论。
- RX/TX 同源时钟 ΔLO ≈ 0（板内）；对 433.65MHz 空口实测 ΔLO ≈ −0.01ppm。
- 板上调制产生正解是 **writedev 软件波形**（DDS 三音合成有四重坑，已弃案）。
- 采样率/LO 参数**必须读回确认后再分析**（改率失败按错 fs 分析是 STEP6 踩过的假象坑）。
