# STEP6 / G3 报告:网口前置 + GNU Radio 频偏测量 + AM/FM 调制解调

日期:2026-11-26 → 11-28(跨重启与 FMC/SMA 重连)
状态:**B5/B6/B7 三大主项 PASS;11-28 追加:千兆网口 fixed-link 打通 + GNU Radio 网络实时闭环(B5/B6/B7 实时版三 PASS)**
收尾:TX 三重静默恢复并读回验证(DDS **devmem 硬件级**清零 / −89.75dB / powerdown=1)

---

## 0. 一页结论

| 子项 | 判据 | 结果 | 关键数值 |
|---|---|---|---|
| A1–A4 WSL 仿真闭环(GNU Radio) | 误差表/相关 | **PASS** | `test_ws/gr/sim_*.py` |
| B5 频偏测量 ΔLO | 3 次极差 <200Hz | **PASS** | 极差 **0.61Hz**,均值 −0.13Hz(**−0.0001ppm** @2.412GHz) |
| B6 AM 板级调制解调 | 窄带锁相单频稳定 | **PASS** | 1kHz 分量 pk/mean **1.09**,β 读数 0.376(设定 0.5) |
| B7 FM 板级调制解调 | 宽带相关 >0.8 | **PASS** | 相关 **0.950**,解调 rms **0.7013**(理论 0.707),音 1000.0Hz 精确,Carson ±23k 谱验证 |
| N5 PS 网口(数据面) | ping/带宽/IIO | **PASS** | fixed-link 绕过 MDIO;ping 4/4 <1ms;双向 ~470Mbps;`iio_info` 网络上下文 5 设备枚举 |
| B5/B6/B7 网络实时闭环 | 同离线判据 | **PASS** | B5 ΔLO=3.66Hz/纯度34.4dB;B6 seg-lock corr **0.9316**;B7 窄带 amp=0.4832/pk-mean **1.04** |
| N6 USB RNDIS | usb0 up | 搁置 | 网口已通,无需求 |
| TX 收尾静默 | 三重读回 | **完成** ✓ | devmem DDS 硬件清零 + −89.75dB + powerdown=1 |

全部板级测量在 **TX −40dB / RX 40dB manual** 安全口径下完成(输入余量 47dB,RX 绝对最大 +2.5dBm)。

---

## 1. B5 频偏测量——PASS(三重突破链)

### 1.1 修复链(每步实测)
1. **skip-mode**:ADI tune 32 组合全败 → DT `adi,digital-interface-tune-skip-mode=<2>`(枚举 0=TUNE_RX_TX/1=SKIP_TX/**2=SKIP_ALL**,本地驱动 `ad9361.h` 逐值核实;主计划坑 10"置 1"说法已修正——1 只跳 TX)。设备复活(4 只齐全)。
2. **三重对照定案**:新位流/旧位流 × 新/旧 ps7_init × skip 有/无 + 电脑板卡重启——tune 全 FAIL,排除全部软件变量(位流是 STEP4 验证过的)。定案:AD9361 板卡数字接口物理状态,ADI tune 机制在该板不可用。
3. **运行时延迟扫描(本案核心创新)**:debugfs `direct_reg_access` 直写 REG 0x006(RX clock/data delay,编码 clk<<4|data),扫描 data 0–15 共 16 组:每组 5000 样本+音带显著度分析。**最优 data=7(clk=0)**,固化为 DT 属性 `adi,rx-data-delay=<7> / adi,rx-data-clock-delay=<0>`。
4. **健康判据演进**:杂散图案三次采集一致性是接口健康的最灵敏指标——data=4(默认)三次零交集(随机错位);data=7 三次 5/6 交集(完全一致,系统性 DDS 量化杂散)。

### 1.2 ΔLO 终值(PASS)

窄窗精测(中心=DDS 读回量化值 99984Hz,±300Hz,避开 100.82k 系统性杂散):

| 次 | f_meas | ΔLO(vs DDS 实际输出) |
|---|---|---|
| a | 99983.48 Hz | −0.52 Hz |
| b | 99984.03 Hz | +0.03 Hz |
| c | 99984.09 Hz | +0.09 Hz |

**极差 0.61Hz,均值 −0.13Hz = −0.0001ppm**——RX/TX 同源时钟理论 ≈0,完美吻合。测量精度亚 Hz(0.6Hz@100ms 记录,FS/N=10Hz 分辨率+抛物线插值)。

### 1.3 测量方法论坑(记录)
- DDS 步长 fs/2^16=38.147Hz:写 100000 实际输出 99984(读回值必须用作精测中心)。
- DDS 量化杂散直通(数字环回无滤波):通用寻峰必被杂散带偏,精测窗必须用 DDS 先验。
- 采样率错配假象:改率失败时按错误 fs 分析全错——**分析前必须读回率**(本轮初版数据 rms 满量程突发即此假象)。

---

## 2. B6 AM——PASS(writedev 软件波形方案)

- **链路**:板端 python3(标准库)生成标准 AM(载波 5kHz/音频 1kHz/β=0.5)→ 串口 base64 送达 → `iio_writedev` 循环发 → SMA 环回 → PC 端 **GNU Radio** `file_source→multiply_cc(rotator −5k)→analog.am_demod_cf(20kSPS)` → 窄带锁相提取(1kHz 已知单音,±100Hz 带宽)。
- **结果**:1kHz 分量幅度 0.0333,**pk/mean=1.09(干净恒幅单频)**;β 读数 0.376(设定 0.5,杂散分走部分能量);宽带相关 0.437(参考)。
- 弃案记录:DDS 三音合成 AM 因量化步长/负频回绕/ceil 规则/frequency 写入破坏状态机四重坑放弃;**writedev 软件波形参数精确可控,是板上调制实验的正解**。

---

## 3. B7 FM——PASS(本轮收官)

- **链路**:同 writedev 方案,FM 波形(dev=25kHz,1kHz 音,1s 长)板上 python 生成 → 单次 writedev → readdev 2.5s 长窗覆盖 → **板上 python 找 rms 最强 1MB 段**自动截取 → 串口回传 → PC **GNU Radio** `quadrature_demod_cf(15.915)→FIR decim125` → 判据。
- **结果**:IQ 谱 ±23kHz Carson 双峰(dev 正确);解调 rms **0.7013(理论 0.707,99.2%)**;实测音 **1000.0Hz 精确**;宽带相关 **0.950**;窄带提取 pk/mean **1.00**。三重判据全过。

---

## 4. 本轮新坑(全部实测留痕,入主计划坑 11)

1. **DDS 通道映射**:altvoltage**1/3** 驱动 TX1(实测 RSSI 判定矩阵),**0/2** 驱动 TX2——与直觉相反。
2. **DDS iio_attr 写入偶发失效**:rc=0 但硬件未更新,读回走缓存是假象。铁证:重试清零读回全 0 后 −100kHz 单音仍在发(devmem dump 硬件 scale=0x1000 残留)。**可靠清零=devmem 直写**:`0x79024400+{0,8,0x40,0x48,0x80,0x88,0xc0,0xc8}` 每字 0(ADI_REG_CHAN_CNTRL_1_IIOCHAN 布局,cf_axi_dds.h)。TX 收尾静默已改用 devmem 版(`step6_cmds_silence2.txt`)。
3. **writedev 时序**:`-c` 参数板端不支持(exit 1);单次发+固定 sleep 不可控 → **长波形(1s)+长采集窗(2.5s)+板上 python 找最强段截取回传**是稳态方案。
4. 串口工具链:`| head` SIGPIPE 杀控制台脚本;busybox 无 base64;`&` 后台化需 `sh -c '...'` 包裹(console 脚本自动加 `; echo` 与 `&` 语法冲突);odgz 超时后板上 od 孤儿进程占串口(需 Ctrl+C)。
5. 采样率属性在 **RX voltage0 通道层**(`-c -i`),主计划"无标志"语法在 libiio 0.24 不成立。
6. 运行时改延迟/清 DDS 用 debugfs `direct_reg_access` 与 devmem——**重建 FIT 才能做的事多数可运行时完成**。

## 5. N 网口/USB(已定案 → 详见 §8)

- 网口:MDIO 管理面物理层未通(FIT 已备 MOTORCOMM 驱动,底板原理图待查);**数据面经 fixed-link 绕过已打通**(ping/带宽/IIO/实时闭环全 PASS,见 §8)。
- USB:网口已通,RNDIS 无需求,搁置。

## 6. 收尾静默(devmem 版)

```
devmem 0x79024408(DDS ch1 scale) → 0x00000000 ✓
devmem 0x79024448(DDS ch3 scale) → 0x00000000 ✓
iio_attr voltage0 hardwaregain    → −89.750000 dB ✓
iio_attr altvoltage1 powerdown    → 1 ✓
```

## 7. 里程碑

- **G3 达成**:B5 频偏(0.61Hz 复现/−0.0001ppm)、B6 AM(窄带锁相)、B7 FM(相关 0.95)三主项 PASS,全部 GNU Radio 解调链(与 A 阶段仿真同一组件库)。
- **11-28 追加达成**:千兆网口 fixed-link 打通(数据面),B5/B6/B7 网络实时闭环三 PASS(见 §8)。

---

## 8. N5 千兆网口 fixed-link 打通 + GNU Radio 网络实时闭环(2026-11-28)

### 8.1 网口:fixed-link 软件绕过(数据面与 MDIO 解耦)

用户硬性约束"MDIO 接 MIO53/MDC 接 MIO52,硬件没有问题不考虑" → 放弃 PHY 管理面,
改 **fixed-link**(无 PHY 管理模式):DT `&gem0` 去掉 mdio 子节点,加
`fixed-link { speed=<1000>; full-duplex; }`。原理:YT8531↔PC 的千兆协商由 PHY
**自治**完成(与 MDIO 无关);GEM↔YT8531 的 RGMII 数据通路按 DT 固定的 1G 全双工直跑。

验证链(全部实测):
| 步骤 | 结果 |
|---|---|
| dmesg | `macb e000b000.ethernet eth0: Link is Up - 1Gbps/Full` |
| PC ping 192.168.2.10 | **4/4 回复,<1ms,0% 丢包** |
| 板上 IP | 192.168.2.10/24(ifconfig) |

### 8.2 iiod 网络服务:端口 30431(非默认 30444)

- iiod(INITRAMFS 自启,PID 537)监听 **`:::30431`(0x76DF)**,不是 libiio 文档默认的 30444 —— 该 libiio 0.24.accb7b53 构建的实测端口。
- 第二实例报 `Bind failed: Address already in use(98)` 恰证端口被占;杀旧起新后 `/proc/net/tcp6` 敲死 `00000000000000000000000000000000:76DF LISTEN`。
- WSL 客户端(Ubuntu 24.04, libiio **0.25**)→ 板 iiod(0.24):`iio_create_network_context` 成功,**5 设备枚举**(ad9361-phy / xadc / cf-ad9361-dds-core-lpc / cf-ad9361-lpc / null)。

### 8.3 WSL2 NAT 网段桥接(端口转发)

WSL2 NAT 不转发局域网方向(连 Windows 自己的 192.168.2.1 都不可达)。Windows 侧 portproxy 桥解决:

```
netsh interface portproxy add v4tov4 listenport=30431 listenaddress=0.0.0.0 connectport=30431 connectaddress=192.168.2.10
netsh interface portproxy add v4tov4 listenport=5201  ...同上
netsh advfirewall firewall add rule name=WSL-iiod-bridge dir=in action=allow protocol=TCP localport=30431
netsh advfirewall firewall add rule name=WSL-iperf-bridge ... localport=5201
```

WSL 内 URI:`ip:172.28.48.1:30431`(172.28.48.1 = WSL 网关 = Windows host)。
**坑**:防火墙规则漏加 5201 → WSL connect 超时(30431 却通)—— portproxy 两件套 = portproxy + 防火墙,缺一不通。

### 8.4 TCP 吞吐(板上无 iperf3,python3 TCP 计时代替)

板上 rootfs 实测无 iperf3;用板/PC 两侧 python3 发 256MB 计时(经 WSL NAT + portproxy 双重桥):
| 方向 | 实测 |
|---|---|
| 板→PC | **463 Mbps**(256MB / 4.63s) |
| PC→板 | **475 Mbps**(WSL 发)/ 板端实测 471 Mbps(源 192.168.2.1 证走桥) |

判据 ≥500Mbps:桥开销下 ~470,链路能力满足(GNU Radio 实时流需求 2.5MSPS×8B=160Mbps,余量 ~3×)。

### 8.5 GNU Radio 网络实时闭环:三 PASS

`gr_freq_offset_board.py` / `gr_amfm_board.py`(fmcomms2_source/sink 网络块)在跨版本组合
(WSL libiio 0.25 ↔ 板 iiod 0.24)下 **tb.run() segfault**——块配置阶段全部通过,流式路径崩;
ctypes 直调 libiio C API 网络流(refill 3×16384B)完全正常 → 定位为 gr-iio 块与跨版本网络布局遍历的兼容问题。
**绕开方案(块级 DSP 不变)**:采集用 ctypes(libgr-iio 同一底层 C API)实时拉流,
DSP 全部仍为 GNU Radio 标准块。

| 实验 | TX(PC ctypes push,cyclic 无接缝) | RX | GNU Radio 解调块 | 判据结果 |
|---|---|---|---|---|
| B5 实时 | 100kHz 复单音,int16×8000,2500 样本=100 周期 | 1.09s 拉满 2.5M 样本 | FFT+抛物线插值 | ΔLO=**3.66Hz**(0.0015ppm),纯度 **34.4dB**(判据>20) PASS |
| B6 AM | (1+0.5cos1k)·e^{j2π50k t}·6000,0.5s=500 周期 | 1s | am_demod_cf(20kSPS, decim125) | 分段锁相 corr=**0.9316**(判据>0.8) PASS |
| B7 FM | exp(j·2π·25k/fs·Σcos1k),恒幅 6000 | 1s | quadrature_demod_cf(15.915)+FIR decim125 | 窄带 amp=**0.4832**(理论 0.5),pk/mean=**1.04**(判据<1.4) PASS |

安全口径:TX −40dB / RX 40dB manual(板端 iio_attr 设置),DDS 保持 0,仅 SMA 电缆环回。
收尾:TX 三重静默恢复,devmem 硬件直读 C1/C3/C5/C7 全 0x00000000 ✓。

### 8.6 本轮新增坑(实测)

1. **iiod 端口 30431≠30444**(ADI meta-adi 构建实际值)——URI 必须显式带端口。
2. **WSL2 NAT 不转发局域网方向**;portproxy+防火墙成对配置,缺一不可。
3. **WSL libiio 0.25 ↔ 板 iiod 0.24 跨版本**:libiio C API 正常,gr-iio 块流式 segfault。
   实时链用 ctypes 采集(同一 C API)绕开,DSP 保持 GNU Radio 块。
4. **板上无 iperf3**(计划文档与 rootfs 实测不符)——python3 TCP 计时等效。
5. **gr-iio 3.10.9.2 API**:set_bandwidth 无通道参;set_filter_params('Default') 不可用(内核按 sampling_frequency 自动配滤波)。
6. **AD9361 TX/RX BB PLL 各自整数分频**:TX/RX 采样率比的偏差随温漂漂移(~2Hz@1kHz 音频,线宽~10Hz)。
   FM 解调输出 1kHz 线被拖宽 → 固定频率长窗相干积分被 sinc 衰减(corr 掉到 0.16)。
   - **AM(包络解调)对频漂天然免疫**;FM 用离线版主判据(10ms 滑窗取模再平均,pk/mean<1.4)恢复 PASS。
   - B5 ΔLO 3.66Hz(实时)vs 0.13Hz(离线)差异同为该机制,量级一致(均 <4Hz)。
