[CmdletBinding()]
param(
    [Parameter(Mandatory)][string]$Pythonw,
    [Parameter(Mandatory)][string]$ConfigPath,
    [Parameter(Mandatory)][string]$Account
)
$ErrorActionPreference = 'Stop'
$agent = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot 'host.py')).Path
$config = (Resolve-Path -LiteralPath $ConfigPath).Path
$exe = (Resolve-Path -LiteralPath $Pythonw).Path
$action = New-ScheduledTaskAction -Execute $exe -Argument ('"' + $agent + '" --config "' + $config + '"') -WorkingDirectory $PSScriptRoot
$principal = New-ScheduledTaskPrincipal -UserId $Account -LogonType S4U -RunLevel Limited
$options = New-ScheduledTaskSettingsSet -StartWhenAvailable -RestartCount 5 -RestartInterval (New-TimeSpan -Minutes 1) -ExecutionTimeLimit ([TimeSpan]::Zero) -MultipleInstances IgnoreNew -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries
Register-ScheduledTask -TaskName 'BUSHIRI ATM10 Host' -Action $action -Principal $principal -Trigger (New-ScheduledTaskTrigger -AtStartup) -Settings $options -Force | Out-Null
