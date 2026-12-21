# 安装/更新「自动续火花」计划任务
# 每天 00:10 与 09:30 各执行一次；当天已发过会自动跳过。
# 用法：powershell -ExecutionPolicy Bypass -File .\安装定时任务.ps1

param(
    [string]$TaskName = "SparkAutoDaily",
    [string]$Time1 = "00:10",
    [string]$Time2 = "09:30"
)

$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $MyInvocation.MyCommand.Path
$script = Join-Path $root "spark_auto.py"

if (-not (Test-Path -LiteralPath $script)) {
    Write-Host "没找到 spark_auto.py，请把本脚本和程序放在同一个文件夹里。" -ForegroundColor Red
    exit 1
}

function Find-Python {
    $override = Join-Path $root "python-path.txt"
    if (Test-Path -LiteralPath $override) {
        $p = (Get-Content -LiteralPath $override -TotalCount 1).Trim().Trim('"')
        if ($p -and (Test-Path -LiteralPath $p)) { return $p }
    }
    $cands = @()
    if ($env:LOCALAPPDATA) { $cands += (Join-Path $env:LOCALAPPDATA "Programs\Python\Python312\python.exe") }
    $cands += "C:\Python312\python.exe"
    $cands += (Get-ChildItem "C:\Users\*\AppData\Local\Programs\Python\Python31*\python.exe" -ErrorAction SilentlyContinue |
               Sort-Object FullName -Descending | ForEach-Object { $_.FullName })
    foreach ($c in $cands) { if ($c -and (Test-Path -LiteralPath $c)) { return $c } }
    $cmd = Get-Command python.exe -ErrorAction SilentlyContinue
    if ($cmd) { return $cmd.Source }
    return $null
}

$py = Find-Python
if (-not $py) {
    Write-Host "没找到 python.exe。" -ForegroundColor Red
    Write-Host "装好 Python 3.12 后重试，或在本文件夹新建 python-path.txt 写一行 python.exe 的完整路径。"
    exit 1
}

$pyw = Join-Path (Split-Path -Parent $py) "pythonw.exe"
if (-not (Test-Path -LiteralPath $pyw)) { $pyw = $py }

& $py -c "import playwright" 2>$null
if ($LASTEXITCODE -ne 0) {
    Write-Host "警告：这个 Python 还没装 playwright，先执行  pip install playwright" -ForegroundColor Yellow
}

$tomorrow = (Get-Date).AddDays(1).ToString("yyyy-MM-dd")
$d1 = $tomorrow + "T" + $Time1 + ":00"
$d2 = $tomorrow + "T" + $Time2 + ":00"

$xml = @"
<?xml version="1.0" encoding="UTF-16"?>
<Task version="1.2" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">
  <RegistrationInfo>
    <Description>每天自动续火花（$Time1 / $Time2）</Description>
  </RegistrationInfo>
  <Triggers>
    <CalendarTrigger>
      <StartBoundary>$d1</StartBoundary>
      <Enabled>true</Enabled>
      <ScheduleByDay><DaysInterval>1</DaysInterval></ScheduleByDay>
    </CalendarTrigger>
    <CalendarTrigger>
      <StartBoundary>$d2</StartBoundary>
      <Enabled>true</Enabled>
      <ScheduleByDay><DaysInterval>1</DaysInterval></ScheduleByDay>
    </CalendarTrigger>
  </Triggers>
  <Principals>
    <Principal id="Author">
      <LogonType>InteractiveToken</LogonType>
      <RunLevel>LeastPrivilege</RunLevel>
    </Principal>
  </Principals>
  <Settings>
    <MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy>
    <DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>
    <StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>
    <AllowHardTerminate>true</AllowHardTerminate>
    <StartWhenAvailable>false</StartWhenAvailable>
    <RunOnlyIfNetworkAvailable>false</RunOnlyIfNetworkAvailable>
    <IdleSettings>
      <StopOnIdleEnd>false</StopOnIdleEnd>
      <RestartOnIdle>false</RestartOnIdle>
    </IdleSettings>
    <AllowStartOnDemand>true</AllowStartOnDemand>
    <Enabled>true</Enabled>
    <Hidden>false</Hidden>
    <RunOnlyIfIdle>false</RunOnlyIfIdle>
    <WakeToRun>false</WakeToRun>
    <ExecutionTimeLimit>PT2H</ExecutionTimeLimit>
    <Priority>7</Priority>
  </Settings>
  <Actions Context="Author">
    <Exec>
      <Command>$pyw</Command>
      <Arguments>"$script" daemon</Arguments>
      <WorkingDirectory>$root</WorkingDirectory>
    </Exec>
  </Actions>
</Task>
"@

$tmp = Join-Path $env:TEMP ("spark_task_" + [guid]::NewGuid().ToString("N") + ".xml")
[System.IO.File]::WriteAllText($tmp, $xml, (New-Object System.Text.UnicodeEncoding($false, $true)))
schtasks /create /tn $TaskName /xml $tmp /f | Out-Null
$code = $LASTEXITCODE
Remove-Item -LiteralPath $tmp -Force -ErrorAction SilentlyContinue
if ($code -ne 0) {
    Write-Host "创建计划任务失败（代码 $code），可以试试右键「以管理员身份运行 PowerShell」再执行。" -ForegroundColor Red
    exit $code
}

schtasks /query /tn $TaskName /fo LIST
Write-Host ""
Write-Host "已安装计划任务 ${TaskName}：每天 $Time1 与 $Time2 自动续火花。" -ForegroundColor Green
Write-Host "取消：schtasks /delete /tn $TaskName /f"
