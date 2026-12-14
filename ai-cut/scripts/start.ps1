# Windows PowerShell 5.1+ or PowerShell 7. Only "setup" may install the first Python.
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$base = if ($env:AICUT_HOME) { $env:AICUT_HOME } else { Join-Path $env:LOCALAPPDATA 'AI-Cut' }
$py = Join-Path $base 'venv\Scripts\python.exe'
$entry = Join-Path $root 'cut'
if (Test-Path -LiteralPath $py -PathType Leaf) {
    & $py -X utf8 -B $entry @args
    exit $LASTEXITCODE
}
foreach ($name in @('python.exe','py.exe')) {
    $app = Get-Command $name -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($app -and $app.Source -notlike '*\WindowsApps\*') {
        & $app.Source -X utf8 -B $entry @args
        exit $LASTEXITCODE
    }
}
if ($env:PROCESSOR_ARCHITECTURE -ne 'AMD64' -or $args[0] -ne 'setup') {
    throw 'AI Cut needs Python. On Windows x64 run scripts\start.ps1 setup.'
}
if ($args -contains '--plan' -or $args -contains '--help') {
    Write-Output 'Python is absent. Run setup to prepare a private Python 3.11 with uv before model selection.'
    exit 2
}
if ($args -notcontains '--yes' -and (Read-Host 'Download private uv and Python 3.11? [y/N]') -notin @('y','yes')) {
    exit 1
}
$uv = Join-Path $base 'bin\uv.exe'
if (-not (Test-Path -LiteralPath $uv -PathType Leaf)) {
    $info = (Get-Content -Raw -LiteralPath (Join-Path $root 'assets\tools.json') | ConvertFrom-Json).win32.uv
    [IO.Directory]::CreateDirectory((Split-Path -Parent $uv)) | Out-Null
    $tmp = Join-Path $base ([guid]::NewGuid().ToString())
    New-Item -Type Directory -Path $tmp | Out-Null
    try {
        $zip = Join-Path $tmp 'uv.zip'
        Invoke-WebRequest -Uri $info[0] -OutFile $zip -UseBasicParsing
        if ((Get-FileHash -LiteralPath $zip -Algorithm SHA256).Hash -ne $info[1]) {
            throw 'Invalid uv SHA-256'
        }
        Expand-Archive -LiteralPath $zip -DestinationPath $tmp
        $tool = Get-ChildItem -LiteralPath $tmp -Filter uv.exe -File -Recurse | Select-Object -First 1
        Move-Item -LiteralPath $tool.FullName -Destination $uv
    } finally {
        Remove-Item -Recurse -Force -LiteralPath $tmp
    }
}
$env:UV_PYTHON_INSTALL_DIR = Join-Path $base 'python'
$env:UV_NO_CONFIG = '1'
$env:UV_SYSTEM_CERTS = 'true'
& $uv python install 3.11 --no-bin
if ($LASTEXITCODE) { exit $LASTEXITCODE }
$py = & $uv python find --managed-python 3.11
if ($LASTEXITCODE) { exit $LASTEXITCODE }
& $py -X utf8 -B $entry @args
exit $LASTEXITCODE
