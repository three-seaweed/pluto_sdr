@echo off
rem run_theremin.bat — Windows 双击入口：在 WSL Ubuntu 里启动 SDR 特雷门琴
rem 用法：双击 = 板卡实机演奏模式；带参数则透传给 theremin.py
rem   run_theremin.bat sim          无板卡仿真（先试这个！）
rem   run_theremin.bat play         板卡实机演奏（默认）
rem   run_theremin.bat radar        多普勒听音
rem   run_theremin.bat survey       RX-only 频点占用扫描
rem   run_theremin.bat status       查板卡状态
setlocal
set ARGS=%*
if "%ARGS%"=="" set ARGS=play
rem 动态定位脚本所在目录并转换为 WSL 路径，使用系统 Python（GNU Radio 为 apt 系统包）
set SCRIPT_DIR=%~dp0
for /f "delims=" %%I in ('wsl -d Ubuntu -- wslpath -u "%SCRIPT_DIR:~0,-1%"') do set WSL_DIR=%%I
wsl -d Ubuntu -- bash -c "cd '%WSL_DIR%' && /usr/bin/python3 theremin.py %ARGS%"
pause
