param([string]$Port = "COM8")
$port2 = New-Object System.IO.Ports.SerialPort $Port,115200,None,8,One
$port2.ReadTimeout = 200
try { $port2.Open() } catch { Write-Output "OPEN_FAIL ${Port}: $_"; exit 1 }
Write-Output "UART_CAPTURE_STARTED $Port"
$out = "C:\Users\me\seme5\SDR\zynq\test_ws\L5_uart_$Port.log"
while ($true) {
  try {
    $s = $port2.ReadExisting()
    if ($s.Length -gt 0) {
      $ts = Get-Date -Format "HH:mm:ss.fff"
      Add-Content -Path $out -Value "[$ts] $s" -Encoding UTF8
    }
  } catch {}
  Start-Sleep -Milliseconds 50
}
