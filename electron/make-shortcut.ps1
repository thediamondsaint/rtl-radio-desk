# Place a Radio Desk shortcut on the desktop, pointing at Electron with our icon.
$ErrorActionPreference = 'Stop'
$here = (Resolve-Path $PSScriptRoot).Path
$exe  = Join-Path $here 'node_modules\electron\dist\electron.exe'
if (-not (Test-Path $exe)) { throw "Electron is not installed. Run 'npm ci' in $here first." }

# Keep the icon current.
python (Join-Path $here 'build-icon.py') | Out-Null
$icon = Join-Path $here 'assets\radio-desk.ico'

$link = Join-Path ([Environment]::GetFolderPath('Desktop')) 'Radio Desk.lnk'
$shell = New-Object -ComObject WScript.Shell
$shortcut = $shell.CreateShortcut($link)
$shortcut.TargetPath = $exe
$shortcut.Arguments = '"' + $here + '"'
$shortcut.WorkingDirectory = $here
$shortcut.IconLocation = "$icon,0"
$shortcut.Description = 'Radio Desk - RTL-SDR receiver'
$shortcut.Save()

if (Test-Path $link) { Write-Host "Desktop shortcut ready: $link" } else { throw 'Shortcut was not created.' }
