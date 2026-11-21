$port = New-Object System.IO.Ports.SerialPort COM9,115200,None,8,One
$port.ReadTimeout = 200
try { $port.Open() } catch { Write-Output "OPEN_FAIL: $_"; exit 1 }
Write-Output "UART_CAPTURE_STARTED COM9"
$out = "C:\Users\me\seme5\SDR\zynq\test_ws\uart_capture.log"
while ($true) {
  try {
    $s = $port.ReadExisting()
    if ($s.Length -gt 0) {
      $ts = Get-Date -Format "HH:mm:ss.fff"
      Add-Content -Path $out -Value "[$ts] $s" -Encoding UTF8
    }
  } catch {}
  Start-Sleep -Milliseconds 100
}
