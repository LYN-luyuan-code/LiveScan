param([switch]$Shortcut)
$ErrorActionPreference = 'Stop'
$root = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot '..')).Path
Push-Location -LiteralPath $root
try {
    dotnet publish frontend/desktop/LiveScan.csproj -c Release --artifacts-path builds/desktop-artifacts -o builds/desktop/3.7 --nologo -p:DebugType=None -p:DebugSymbols=false
    if ($LASTEXITCODE -ne 0) { throw 'Desktop publish failed.' }
    $app = (Resolve-Path -LiteralPath 'builds/desktop/3.7/LiveScan.exe').Path
    if ($Shortcut) {
        $desktop = [Environment]::GetFolderPath('DesktopDirectory')
        # Keep this script ASCII-compatible for Windows PowerShell 5.1.
        $title = -join [char[]](0x5B9E,0x65F6,0x9AD8,0x65AF,0x20,0xB7,0x20,0x684C,0x9762,0x63A7,0x5236,0x53F0)
        $shell = New-Object -ComObject WScript.Shell
        $path = Join-Path $desktop ($title + '.lnk')
        $link = $shell.CreateShortcut($path)
        if (Test-Path -LiteralPath $path) {
            # Only migrate this project's own shortcut. Leave the running
            # 1.9 executable and any unrelated shortcuts untouched.
            $legacy = Join-Path $root 'builds\desktop\LiveScan.exe'
            $previous = Join-Path $root 'builds\desktop\2.0\LiveScan.exe'
            $v3 = Join-Path $root 'builds\desktop\3.0\LiveScan.exe'
            $v31 = Join-Path $root 'builds\desktop\3.1\LiveScan.exe'
            $v32 = Join-Path $root 'builds\desktop\3.2\LiveScan.exe'
            $v33 = Join-Path $root 'builds\desktop\3.3\LiveScan.exe'
            $v34 = Join-Path $root 'builds\desktop\3.4\LiveScan.exe'
            $v35 = Join-Path $root 'builds\desktop\3.5\LiveScan.exe'
            $v36 = Join-Path $root 'builds\desktop\3.6\LiveScan.exe'
            if (($link.TargetPath -notin @($app,$legacy,$previous,$v3,$v31,$v32,$v33,$v34,$v35,$v36)) -or
                $link.WorkingDirectory -ne $root -or $link.Arguments) {
                throw 'Shortcut name already in use. No shortcut was changed.'
            }
        }
        $link.TargetPath = $app
        $link.WorkingDirectory = $root
        $link.Description = $title
        $link.IconLocation = "$app,0"
        $link.Save()
        $check = $shell.CreateShortcut($path)
        if ($check.TargetPath -ne $app -or $check.WorkingDirectory -ne $root) {
            throw 'Desktop shortcut verification failed.'
        }
        Write-Output $path
    }
    Write-Output $app
} finally {
    Pop-Location
}
