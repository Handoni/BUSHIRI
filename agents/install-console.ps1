[CmdletBinding()]
param(
    [string]$InstallDir = (Join-Path $env:LOCALAPPDATA 'BUSHIRI-ATM10'),
    [string]$Pythonw = (Get-Command pythonw.exe -ErrorAction Stop).Source
)
$ErrorActionPreference = 'Stop'
$agentDir = Join-Path $InstallDir 'agents'
$null = New-Item -ItemType Directory -Path $agentDir -Force
$script = [IO.Path]::GetFullPath((Join-Path $agentDir 'console.py'))
foreach ($file in @('common.py', 'idle.py', 'console_commands.py', 'console.py')) {
    $source = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot $file)).Path
    $target = [IO.Path]::GetFullPath((Join-Path $agentDir $file))
    if ($source -ne $target) {
        Copy-Item -LiteralPath $source -Destination $target -Force
    }
}
$exe = (Resolve-Path -LiteralPath $Pythonw).Path
$state = Join-Path $InstallDir 'atm10-state'
$arguments = '"' + $script + '" --state-dir "' + $state + '"'
$shortcuts = New-Object -ComObject WScript.Shell
foreach ($location in @('Startup', 'DesktopDirectory')) {
    $folder = [Environment]::GetFolderPath($location)
    $link = $shortcuts.CreateShortcut((Join-Path $folder 'BUSHIRI ATM10 Console.lnk'))
    $link.TargetPath = $exe
    $link.WorkingDirectory = $agentDir
    $link.Arguments = if ($location -eq 'DesktopDirectory') { $arguments + ' --show' } else { $arguments }
    $link.Save()
}
# Launch from the interactive shell so the viewer survives the installer's exit.
$desktopShell = New-Object -ComObject Shell.Application
$desktopShell.ShellExecute($exe, ($arguments + ' --show'), $agentDir, 'open', 1)
