# L4 ILA 准备报告（PL 侧，未上板）

日期：2026-11-20 · 工程：hdl/projects/fmcomms2/mlk_l1_7020（hdl 2021_r2, Vivado 2021.2, xc7z020clg484-1）

## 1. 目的

上板前给 mlk_l1_7020 工程插入 ILA，验证 AD9361 数据口：
- **data_clk**（rx_clk，XDC M19/N20 差分，4×fs ≈ 122.88MHz）有时钟翻转；
- **rx_frame** 有规则帧脉冲；**rx_data[5:0]** 非恒定。

## 2. 改了什么

| 文件 | 内容 |
|---|---|
| `l4_build.tcl`（新增） | 全自动 ILA 构建：ADI 正常建工程+综合 → 打开综合网表定位真实 net → 在内存中 create_debug_core 插入 ILA → opt/place/route → bit + ltx |
| `system_top_l4_ila.bit` / `.ltx`（新增产物） | 含 ILA 的新 bit 与探针文件 |
| `../test_ws/l4_ila_capture.tcl`（新增） | 上板抓取脚本（hw_manager 流程） |

**未改**：system_top.v、system_bd.tcl、system_constr.xdc、任何库文件（BD 免手改）。

插入方式（与"mark_debug 手改顶层"不同，效果等价且免改源码）：综合后直接在网表上定位并连接探针。探针全部在 **rx_clk（l_clk）域**：

| 探针 | 信号（网表实测名） | 宽度 | 含义 |
|---|---|---|---|
| clk | `.../axi_ad9361/inst/i_dev_if/...i_rx_data/clk`（= l_clk，BUFG 后 rx data_clk） | 1 | ILA 采样时钟 = data_clk 本身 |
| probe0 | 同上（data_clk 自探） | 1 | 时钟活动性 |
| probe1 | `i_dev_if/i_rx_frame` IDDR Q1/Q2（rx_frame_s 两相位） | 2 | rx_frame 波形 |
| probe2 | `i_dev_if/g_rx_data[*]/i_rx_data` IDDR Q1（rx_data_1_s） | 6 | rx_data 奇样本 |
| probe3 | 同上 IDDR Q2（rx_data_0_s） | 6 | rx_data 偶样本 |

ILA 配置：C_DATA_DEPTH 1024，C_INPUT_PIPE_STAGES 2，无 trig in/out，C_ADV_TRIGGER false，ALL_PROBE_SAME_MU true。
**dbg_hub 时钟特意挂 sys_cpu_clk（PS7 FCLK0, 100MHz）**：即使 rx_clk 死（正是要验证的故障），JTAG/ILA 枚举仍存活，失败模式可观测。

## 3. 编译结果（l4_build.log，2026-11-20 21:42 完成）

- 全部 22 个 IP OOC 综合 + 顶层综合 OK，无黑盒（L4_NO_BLACKBOX）
- DRC：**0 Errors**（25 Warnings, 24 Advisories，均为常规提示）
- Timing（l4_timing_np.log）：**WNS +0.553ns / WHS +0.028ns / WPWS +0.264ns，全部满足**（基线 slack +8.416ns，插 ILA 后收敛仍为正）
- bit：system_top_l4_ila.bit（2,226,236 B，压缩），含 u_ila_0 + dbg_hub（log 见 Chipscope 16-329 两个核生成）
- ltx：system_top_l4_ila.ltx（probe0–3 齐全）
- 产物均在 hdl/projects/fmcomms2/mlk_l1_7020/，工程结构未变；`system_top.bit`（无 ILA 基线）仍在 impl_1 目录不受影响

## 4. 抓取脚本用法

`test_ws/l4_ila_capture.tcl`（干净环境手法，同 build_stage3.sh）：

```
cmd.exe /d /c "set HOME=& set WSLENV=& set PATH=C:\WINDOWS\system32;C:\WINDOWS;C:\Xilinx\Vivado\2021.2\bin&& C:\Xilinx\Vivado\2021.2\bin\vivado.bat -mode batch -source C:\Users\me\seme5\SDR\zynq\test_ws\l4_ila_capture.tcl -nojournal -nolog"
```

流程：open_hw_manager → connect_hw_server → open_hw_target(15MHz) → program system_top_l4_ila.bit + ltx →
抓1：TRIGGER_MODE IMMEDIATE，1024 深度，导出 `test_ws/l4_ila_data/l4_cap1_immediate.csv/.vcd`；
抓2：probe1 (rx_frame) BASIC 触发（eq2'b01），导出 `l4_cap2_frame.csv/.vcd`。

**推荐顺序**：烧 bit → xsdb 跑 ps7_init + ps7_post_config + dow no-OS ad9361.elf（AD9361 初始化后 data_clk 才确定有输出）→ 再执行抓取。

## 5. 判据

| # | 观察 | 结论 |
|---|---|---|
| 1 | ILA 能触发并导出满 1024 样本 | **data_clk 在翻转**（ILA 时钟即 rx_clk；时钟停则 wait_on_hw_ila 永不返回，脚本已内置该提示）|
| 2 | probe1 (rx_frame) 呈规则帧脉冲（全双工 50% 占空，DDR 双相位交替） | 帧正常 |
| 3 | probe2/probe3 (rx_data) 非恒定（ADC 噪底翻转） | 数据正常 |
| 反例 | ILA 枚举到（dbg_hub 在 100MHz 存活）但 wait_on_hw_ila 挂死 | M19/N20 无时钟 → 查 AD9361 供电/EN/TXNRX/引脚映射 |

## 6. 遗留 / 边界

- **TX LVDS 数字调谐失败（坑 10）本轮未解决也未直接观测**：本 ILA 只探 RX 侧（data_clk/rx_frame/rx_data）。若 L5 自环 FFT 异常需查 TX，可在 l4_build.tcl 中追加 ODDR 侧探针（i_dev_if/g_tx_data[*] 的 tx_data_1_s/tx_data_0_s、tx_frame、tx_clk_out）重建一轮，方法完全相同。
- probe0 探的是时钟网本身：ILA 用同一时钟采样，probe0 读数可能恒 1（建立时间窗口），**活动性判据以"能完成 1024 样本捕获"为准**，不依赖 probe0 翻转。
- 上板执行需等 lead 通知板卡释放（L5 占用中）；本阶段未使用任何 JTAG/UART/板卡资源。
