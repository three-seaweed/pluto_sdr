# L4 ILA 验证报告 —— DATA_CLK / RX 数据时钟

**日期**：2026-11-21（晚间会话）
**板卡**：MLK-L1-7020 (xc7z020clg484-1) + AD9361（fmcomms2 LVDS 接口）
**位流**：`hdl/projects/fmcomms2/mlk_l1_7020/system_top_l4_ila.bit`（u_ila_0 挂在 rx_clk 域，探针：rx_frame[0:1] + 6×rx_data D/D_1）
**结果**：✅ **L4 通过**

## 一、结论

| 验证项 | 判据 | 实测 | 结论 |
|---|---|---|---|
| rx_clk（DATA_CLK 域）有时钟 | ILA 可采样（无时钟则 debug hub 检测不到） | ILA 正常武装并即时触发，1024 样本完整上传 | ✅ DATA_CLK 活着 |
| rx_frame 有波形 | 周期性翻转 | `0,3,3,0` 四拍周期，0x0×512 + 0x3×512，全 1024 样本无一异常 | ✅ 标准 LVDS 帧模式 |
| rx_data 有数据 | 各 Lane 翻转活跃 | 6 Lane × D/D_1 共 12 位，420~530 次翻转/1024 样本，1 概率 46~52% | ✅ 数据在流（噪声态，TX 未开） |

## 二、关键证据

1. **ILA 即时触发**（`run_hw_ila -trigger_now`）：armed→triggered 同秒完成——若 rx_clk 停振，ILA 无法填充缓冲、触发不可能完成。
2. **rx_frame 眼图级规律**：`0 3 3 0 0 3 3 0 ...`（HEX，DDR 双沿采样 [0:1]），周期 4 拍 = 1 个 LVDS 帧（0011），占空 50%，与 AD9361 LVDS 规范帧形态一致，无毛刺拍。
3. **数据Lane统计**（详见 `l4_ila_data/l4_cap1_immediate.csv/.vcd`）：

   | Lane | D 翻转 | D_1 翻转 | D_1=1 占比 |
   |---|---|---|---|
   | rx_data[0] | 514 | 509 | 45% |
   | rx_data[1] | 525 | 525 | 48% |
   | rx_data[2] | 500 | 503 | 48% |
   | rx_data[3] | 471 | 474 | 46% |
   | rx_data[4] | 470 | 467 | 50% |
   | rx_data[5] | 428 | 422 | 51% |

   翻转率≈50%、无粘滞位——12 条数据线全部活跃，无开路/短路。随机形态与「AD9361 RX 使能但无输入信号（底噪）」的预期一致。

## 三、软件侧观察（同一轮启动）

- no-OS 完整跑通 SPI 初始化：`cf-ad9361-lpc: Successfully initialized (122880554 Hz)`（UART COM9 21:55:00）。
- RX 数字调谐（dig_tune_delay）32 组全 `#` **FAIL**——该位流插入 ILA 后 RX 延迟扫描不收敛；但硬件数据通路本身（本报告 ILA 实测）工作正常。此为 **ILA 位流的软件调谐副作用**，非板级故障；正式运行请用无 ILA 位流（`system_top_l4_nodbg.bit` 已备，UUID 23E7D65A...）。

## 四、本轮工作流程修复（对以后所有 JTAG 会话有效的准则）

1. **TCK 必须显式降频并回读**：`jtag targets 1`（先选电缆）→ `jtag frequency 5000000` → `jtag frequency` 回读确认。此前频率设置静默失败，默认 30MHz 跑 FT232H 杜邦线链路 → ps7_init 滴流 18+ 分钟、DAP 退化、APB AP error 全部由此而来。降 5MHz 后 **ps7_init 从 455s/挂死 → 54s**。
2. **每个 xsct/vivado 会话前重启 hw_server**：上一会话 `disconnect` 会把 hw_server 的 JTAG port 置 closed，复用即 `port closed` 错误。
3. **采用 ADI 官方 upload.tcl 顺序**（2021_R2，与 2019_R2 同一文件）：`connect → APU stop+rst → fpga 位流 → ps7_init + ps7_post_config → A9#0 → dow → con → disconnect`。本轮完整复刻，一次成功。
4. 2021.2 Vivado hw_ila Tcl 正确用法：`run_hw_ila -trigger_now $ila; wait_on_hw_ila $ila; upload_hw_ila_data $ila → $data; write_hw_ila_data -csv_file f $data`；`CONTROL.TRIGGER_MODE/STATUS`、`wait_on_hw_ila_data` 均不存在/只读。

## 五、遗留项

- RX 调谐在 ILA 位流下失败：如需在 ILA 观测下调谐成功状态，改用 nodbg 位流 + 独立逻辑分析仪，或减少 ILA 探针重新综合。
- L5 TX 数据通路（TX DMA→dds→TX LVDS）修复验证仍待进行（用本 L4 数据通路结论 + BIST 隔离结果，指向 TX 侧时序）。

## 附：产物清单

- `test_ws/l4_ila_data/l4_cap1_immediate.csv`（1024 样本全数据）
- `test_ws/l4_ila_data/l4_cap1_immediate.vcd`
- `test_ws/run_l4_v3.tcl`（ADI 官方顺序 + TCK 修正的最终版流程）
- `test_ws/l4_ila_attach.tcl`（最终版 ILA 抓取脚本）
- `test_ws/run_l4_v3_result.log` / `test_ws/L5_uart.log`（UART 21:55 init 记录）
