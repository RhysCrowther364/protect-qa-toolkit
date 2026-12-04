$ErrorActionPreference = 'Stop'
$appDir = $PSScriptRoot
$desktopScript = Join-Path $appDir 'desktop.py'

$pyCmd = Get-Command pythonw.exe -ErrorAction SilentlyContinue
$pyArgs = @('"' + $desktopScript + '"')

if (-not $pyCmd) {
    $pyCmd = Get-Command python.exe -ErrorAction SilentlyContinue
}
if (-not $pyCmd) {
    $pyCmd = Get-Command pyw.exe -ErrorAction SilentlyContinue
    if (-not $pyCmd) {
        $pyCmd = Get-Command py.exe -ErrorAction SilentlyContinue
    }
    if ($pyCmd) {
        $pyArgs = @('-3') + $pyArgs
    }
}

try {
    if (-not $pyCmd) {
        throw "Python 3.10 or newer is required to run Protect QA Toolkit.`n`nPlease install Python (from Microsoft Store or python.org) and double-click Start_QA_Toolkit.cmd again."
    }
    Start-Process -FilePath $pyCmd.Source -ArgumentList $pyArgs -WorkingDirectory $appDir -WindowStyle Hidden
} catch {
    Add-Type -AssemblyName PresentationFramework
    [System.Windows.MessageBox]::Show($_.Exception.Message, 'RWS Protect QA Toolkit') | Out-Null
}
