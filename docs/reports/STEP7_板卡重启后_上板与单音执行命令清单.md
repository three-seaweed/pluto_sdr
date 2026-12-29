# STEP7 板卡重启后：上板 + 单音执行命令清单（整理版，2026-12-01）

适用：MLK Zynq-7020 + AD9361，RF 载波 433.25 MHz（TX/RX LO = 433.15 MHz + 基带 100 kHz 单音）。
工作目录（PC，Git Bash）：`C:\Users\me\seme5\SDR\zynq\test_ws`
所有 WSL 命令发行名为 **`Ubuntu`**（请使用本机 WSL 发行版名，而非 Linux 用户名）。

---

## 第 0 步 · 判断板子是否需要引导

串口插好后先探测板子是否活着：

```bash
cd /c/Users/me/seme5/SDR/zynq/test_ws
python serial_sh.py "uname -a"
```

- **有正常回显** → 板子已在 Linux root shell，跳过第 1 步（JTAG 引导）。
- **串口静默/乱码** → PS 未初始化，执行第 1 步。

---

## 第 1 步 · JTAG 引导（仅当板子静默时）

```bash
cd /c/Users/me/seme5/SDR/zynq/test_ws
# 1) PS 初始化 + 加载 boot 镜像
/c/Xilinx/Vitis/2021.2/bin/xsct.bat run_step4_boot.tcl 2>&1 | tail -25
# 2) kick kernel (bootm)
python boot_recover.py
```

等待串口出现 root shell 提示符（约 10–30 s）。

---

## 第 2 步 · 板端准备（每次开机必做，用串口执行）

### 2a. 硬清 8 个 DDS scale 寄存器（iio_attr 写 DDS 会静默失败，必须 devmem）

```bash
python /c/Users/me/seme5/SDR/zynq/test_ws/serial_sh.py \
  "devmem 0x79024400 32 0" "devmem 0x79024408 32 0" \
  "devmem 0x79024440 32 0" "devmem 0x79024448 32 0" \
  "devmem 0x79024480 32 0" "devmem 0x79024488 32 0" \
  "devmem 0x790244c0 32 0" "devmem 0x790244c8 32 0"
```

### 2b. 修复 eth0 IPv4（重启后大概率丢失；LOWER_UP 但无 IP）

```bash
python /c/Users/me/seme5/SDR/zynq/test_ws/serial_sh.py \
  "ip addr add 192.168.2.10/24 dev eth0" \
  "ping -c 2 192.168.2.1"
```

**注意顺序**：先板→PC ping（教会 Windows ARP），PC→板才通。ping 应 0% loss。

### 2c. 验证链路（PC 侧）

```bash
ping -n 2 192.168.2.10
wsl.exe -d Ubuntu python3 /mnt/c/Users/me/seme5/SDR/zynq/test_ws/probe_iiod.py
```

probe_iiod.py 应打印 OK 并列出 5 个 IIO 设备（ad9361-phy / ad9361-dds / cf-ad9361-lpc 等）。
portproxy 已配置（`0.0.0.0:30431 → 192.168.2.10:30431`，另有 5201），无需重配。

---

## 第 3 步 · 会前占用扫描（发射前必做，RX-only 零发射）

短扫（432–435 窄带，确认 433.25 仍空；产物 scan433.log/png）：

```bash
wsl.exe -d Ubuntu python3 /mnt/c/Users/me/seme5/SDR/zynq/test_ws/gr/gr_scan433.py \
  > /dev/null 2>&1
```

看结果（读脚本自己的 UTF-8 日志，wsl stdout 是块缓冲/可能 UTF-16 不可 Read）：

```bash
cat /c/Users/me/seme5/SDR/zynq/test_ws/gr/scan433.log
```

判据：`结论: 推荐点干净, 可发射`；若推荐点不是 433.15，改用日志末尾打印的 TX 命令。
全带扫（425–445）：`gr_scan433.py --full`（产物自动备份为 scan433_full.*）。

---

## 第 4 步 · 发射单音（RF = 433.25 MHz）

### 4a. 短窗（默认 R5 ≤60s，RTL-SDR 短测用）

```bash
wsl.exe -d Ubuntu python3 /mnt/c/Users/me/seme5/SDR/zynq/test_ws/gr/gr_tone439.py \
  --air --confirm --freq 433150000 --hold 8 \
  | tr -d '\0'
```

### 4b. 8 分钟长窗（R5 偏差已授权，`--cap` 必须显式给；后台运行）

```bash
cd /c/Users/me/seme5/SDR/zynq/test_ws/gr
MSYS_NO_PATHCONV=1 wsl.exe -d Ubuntu python3 \
  /mnt/c/Users/me/seme5/SDR/zynq/test_ws/gr/gr_tone439.py \
  --air --confirm --freq 433150000 --hold 480 --cap 484 --tag tone433 \
  > wsl_tone_stdout.log 2>&1 &
```

参数含义：
- `--freq 433150000`：TX/RX LO = 433.15 MHz；基带 100 kHz → RF 载波 = **433.25 MHz**
- `--hold 480`：TX 保持 480 s 供 RTL-SDR 外测（脚本自动收紧使总辐射 ≤ cap）
- `--cap 484`：总辐射上限（>60 s 时打 R5 偏差横幅，已记录在案）
- 功率自动为 −40 dB（R4 要求 ≤−25 dB），结束后 finally 自动置静 −89.75 dB

长窗期间**验证在空**只能走串口（wsl stdout 块缓冲，日志要到进程退出才落盘）：

```bash
python /c/Users/me/seme5/SDR/zynq/test_ws/serial_sh.py \
  "iio_attr -c -o ad9361-phy voltage0 hardwaregain"
```

读回 TX1 ≈ **−40.000000** = 正在辐射；TX2 = −89.75 静默。

### 4c. 窗口结束与结果

脚本退出后看板内测量（tone433_rx.log，UTF-8 可直接 Read）：
关注 `ΔLO = RX_LO − TX_LO`（三次实测 −1.30 / −0.31 / −0.01 Hz ≈ 0）与 `音显著度`（>20 dB）。

RTL-SDR 外测公式：
```
ppm = (f_rtlsdr − 433.25 MHz) / 433.25 MHz × 1e6
```
（差值 = AD9361 偏差 + RTL-SDR 自身偏差；板内同源 ΔLO ≈ 0）

---

## 第 5 步 · 会后复扫 + 记录单

```bash
# 复扫确认 433.25 无残留（同第 3 步命令，覆盖 scan433.log）
wsl.exe -d Ubuntu python3 /mnt/c/Users/me/seme5/SDR/zynq/test_ws/gr/gr_scan433.py \
  > /dev/null 2>&1
cat /c/Users/me/seme5/SDR/zynq/test_ws/gr/scan433.log

# 确认 TX 已置静（读回应为 -89.75 / -89.75）
python /c/Users/me/seme5/SDR/zynq/test_ws/serial_sh.py \
  "iio_attr -c -o ad9361-phy voltage0 hardwaregain"
```

最后填 `test_ws/STEP7_TX会话记录单.md`（准则 R10 强制）。

---

## 常见故障速查

| 症状 | 原因/处置 |
|---|---|
| `wsl -d <username>` 报无效发行名 | 发行名是 **Ubuntu**（或 Ubuntu-20.04），而非 Linux 用户名 |
| probe_iiod.py ctx NULL | ① 板 eth0 无 IP → 第 2b 步；② 未先板→PC ping（ARP）；③ portproxy 丢失 → `netsh interface portproxy show all` 检查 |
| probe_iiod.py 第 5 个设备 crash | 已修（NULL name 容错）；若复现用旧版就重拉最新文件 |
| 后台 wsl 日志一直是空的 | `wsl \| tr -d '\0'` 块缓冲，退出才落盘；验在空走串口 iio_attr |
| wsl stdout 日志 Read 报二进制 | UTF-16；直接读脚本自己的日志（tone433_rx.log / scan433.log） |
| `serial_sh.py can't open file` | 用绝对路径调用（见上文示例） |
| RX 采不到数（cf-ad9361-lpc） | tune 失败属永久性，skip=2 已固化在 devicetree，勿再试 tune |
| 单音没出现在频谱 | DDS 寄存器残留 → 重跑第 2a 步 devmem 清零后重启脚本 |
| 外部信号 433.330±0.001 MHz | 附近 433 遥控设备（+18.7→+27.4 dB 波动），非我方，勿当成干扰 |

## 已知干净备选点（432–435 全带扫描结论）

434.05 LO / 434.15 RF 最干净（占用度 −0.8 dB）；备选 434.15 / 434.25 / 433.95 / 434.35 LO。
对应命令把 `--freq 433150000` 换成 `--freq 434050000`（RF=434.15 MHz）。
