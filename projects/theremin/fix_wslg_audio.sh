#!/bin/sh
# fix_wslg_audio.sh — 修复 WSLg 音频（pulseaudio 没起来 / 无声）
# 用法（Windows 侧）：wsl --system -- sh /mnt/c/Users/me/seme5/SDR/zynq/test_ws/jifen1/fix_wslg_audio.sh
# 根因：WSLg 重启后 /mnt/wslg/runtime-dir 权限是 777，pulseaudio 拒绝在该目录下运行
#       （dbus: "XDG_RUNTIME_DIR can be written by others"）→ /mnt/wslg/PulseServer 无人创建。
mkdir -p /mnt/wslg/runtime-dir/pulse
chown wslg:wslg /mnt/wslg/runtime-dir/pulse 2>/dev/null
chmod 700 /mnt/wslg/runtime-dir/pulse 2>/dev/null
ln -sf /mnt/wslg/runtime-dir/pulse/native /mnt/wslg/PulseServer
# 若套接字仍未由 WSLGd 创建，则以 wslg 用户手动拉起
if [ ! -S /mnt/wslg/runtime-dir/pulse/native ]; then
  chown wslg:wslg /mnt/wslg/runtime-dir 2>/dev/null
  su -s /bin/sh wslg -c 'export XDG_RUNTIME_DIR=/mnt/wslg/runtime-dir; \
    pulseaudio --exit-idle-time=-1 --disallow-exit -n \
    -L "module-native-protocol-unix socket=/mnt/wslg/runtime-dir/pulse/native auth-anonymous=1" \
    -L "module-rdp-sink sink_name=xrdp-sink server=/mnt/wslg/PulseAudioRDPSink" \
    -L "module-always-sink" \
    --log-target=file:/mnt/wslg/runtime-dir/pulse/pa.log &' 2>/dev/null || \
  python3 - <<'PY'
import os, pwd, subprocess, time
uid = pwd.getpwnam('wslg').pw_uid
env = dict(XDG_RUNTIME_DIR='/mnt/wslg/runtime-dir')
os.makedirs('/mnt/wslg/runtime-dir/pulse', exist_ok=True)
os.chown('/mnt/wslg/runtime-dir/pulse', uid, uid)
cmd = ('pulseaudio --exit-idle-time=-1 --disallow-exit -n '
       '-L "module-native-protocol-unix socket=/mnt/wslg/runtime-dir/pulse/native auth-anonymous=1" '
       '-L "module-rdp-sink sink_name=xrdp-sink server=/mnt/wslg/PulseAudioRDPSink" '
       '-L "module-always-sink" '
       '--log-target=file:/mnt/wslg/runtime-dir/pulse/pa.log')
p = subprocess.Popen(['su', '-s', '/bin/sh', 'wslg', '-c', cmd], env=env,
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
time.sleep(2)
print('pulseaudio pid', p.pid)
PY
fi
sleep 2
ls -la /mnt/wslg/PulseServer /mnt/wslg/runtime-dir/pulse/ 2>/dev/null
