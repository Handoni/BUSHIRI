[CmdletBinding()]
param(
    [string]$InstallDir = (Join-Path $env:LOCALAPPDATA 'BUSHIRI-ATM10'),
    [string]$Pythonw = (Get-Command pythonw.exe -ErrorAction Stop).Source
)
$ErrorActionPreference = 'Stop'
$agentDir = Join-Path $InstallDir 'agents'
$null = New-Item -ItemType Directory -Path $agentDir -Force
$script = [IO.Path]::GetFullPath((Join-Path $agentDir 'console.py'))
foreach ($file in @('common.py', 'idle.py', 'raw_input.py', 'console_commands.py', 'console.py')) {
    $source = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot $file)).Path
    $target = [IO.Path]::GetFullPath((Join-Path $agentDir $file))
    if ($source -ne $target) {
        Copy-Item -LiteralPath $source -Destination $target -Force
    }
}
$exe = (Resolve-Path -LiteralPath $Pythonw).Path
$state = Join-Path $InstallDir 'atm10-state'
$arguments = '"' + $script + '" --state-dir "' + $state + '"'
$account = [Security.Principal.WindowsIdentity]::GetCurrent().Name
$taskName = 'BUSHIRI ATM10 Console'
$action = New-ScheduledTaskAction -Execute $exe -Argument $arguments -WorkingDirectory $agentDir
$principal = New-ScheduledTaskPrincipal -UserId $account -LogonType Interactive -RunLevel Limited
$trigger = New-ScheduledTaskTrigger -AtLogOn -User $account
$options = New-ScheduledTaskSettingsSet -StartWhenAvailable -RestartCount 5 -RestartInterval (New-TimeSpan -Minutes 1) -ExecutionTimeLimit ([TimeSpan]::Zero) -MultipleInstances IgnoreNew -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries
Register-ScheduledTask -TaskName $taskName -Principal $principal -Trigger $trigger -Settings $options -Action $action -Force | Out-Null

$shortcuts = New-Object -ComObject WScript.Shell
$linkName = 'BUSHIRI ATM10 Console.lnk'
$link = $shortcuts.CreateShortcut((Join-Path ([Environment]::GetFolderPath('DesktopDirectory')) $linkName))
$link.TargetPath = $exe
$link.WorkingDirectory = $agentDir
$link.Arguments = $arguments + ' --show'
$link.Save()

# Migrate the old Explorer Startup shortcut after registering the logon task.
$legacyPath = Join-Path ([Environment]::GetFolderPath('Startup')) $linkName
if (Test-Path -LiteralPath $legacyPath) {
    $legacy = $shortcuts.CreateShortcut($legacyPath)
    if ($legacy.TargetPath -eq $exe -and $legacy.Arguments -eq $arguments) {
        Remove-Item -LiteralPath $legacyPath
    }
}
Start-ScheduledTask -TaskName $taskName
