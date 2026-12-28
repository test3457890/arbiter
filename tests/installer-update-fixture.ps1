# Disposable Windows fixture; no network, shortcut, dependencies or app launch.
$ErrorActionPreference = 'Stop'
$repo = Split-Path $PSScriptRoot -Parent
$root = Join-Path ([IO.Path]::GetTempPath()) ("arbiter-update-fixture-" + [guid]::NewGuid().ToString('N'))
[IO.Directory]::CreateDirectory($root) | Out-Null
Add-Type -AssemblyName System.IO.Compression.FileSystem
function New-Package($Name, $Value) {
    $src = Join-Path $root $Name
    $app = Join-Path $src 'arbiter-main'
    foreach ($dir in $app,(Join-Path $app 'src/arbiter/ui'),(Join-Path $app 'config')) {
        [IO.Directory]::CreateDirectory($dir) | Out-Null
    }
    foreach ($file in 'pyproject.toml','START HERE Arbiter.bat','src/arbiter/cli.py','src/arbiter/ui/server.py','src/arbiter/ui/index.html') {
        [IO.File]::WriteAllText((Join-Path $app $file),$Value)
    }
    $zip = Join-Path $root ($Name + '.zip')
    [IO.Compression.ZipFile]::CreateFromDirectory($src,$zip)
    return $zip
}
function Assert-Equal($Expected,$Actual,$Label) {
    if ($Expected -cne $Actual) { throw "$Label failed: $Expected vs $Actual" }
}
function Invoke-Installer($Zip,$Hash,[switch]$Update) {
    $env:ARBITER_SOURCE_ZIP_URL = ([uri]$Zip).AbsoluteUri
    $env:ARBITER_EXPECTED_SHA256 = $Hash
    if ($Update) { & (Join-Path $repo 'Install-Arbiter.cmd') --update --no-launch }
    else { & (Join-Path $repo 'Install-Arbiter.cmd') --no-launch }
    $script:exitCode = $LASTEXITCODE
}
try {
    $env:ARBITER_INSTALL_ROOT = Join-Path $root 'install'
    $env:ARBITER_SKIP_VENV = '1'
    $env:ARBITER_SKIP_SHORTCUT = '1'
    $old = New-Package 'old' 'old'
    $new = New-Package 'new' 'new'
    $oldHash = (Get-FileHash -LiteralPath $old -Algorithm SHA256).Hash
    $newHash = (Get-FileHash -LiteralPath $new -Algorithm SHA256).Hash
    $app = Join-Path $env:ARBITER_INSTALL_ROOT 'app'
    Invoke-Installer $old $oldHash
    Assert-Equal 0 $script:exitCode 'Initial verified fixture installation'
    [IO.Directory]::CreateDirectory((Join-Path $app 'data')) | Out-Null
    [IO.File]::WriteAllText((Join-Path $app 'data/fixture.txt'),'private fixture')
    Invoke-Installer $new ('0'*64) -Update
    if ($script:exitCode -eq 0) { throw 'Wrong checksum accepted.' }
    Assert-Equal 'old' ([IO.File]::ReadAllText((Join-Path $app 'pyproject.toml'))) 'Wrong hash preserves old app'
    Invoke-Installer $new $newHash -Update
    Assert-Equal 0 $script:exitCode 'Verified fixture update'
    Assert-Equal 'new' ([IO.File]::ReadAllText((Join-Path $app 'pyproject.toml'))) 'New app'
    Assert-Equal 'private fixture' ([IO.File]::ReadAllText((Join-Path $app 'data/fixture.txt'))) 'Data preserved'
    $backups = @(Get-ChildItem -LiteralPath (Join-Path $env:ARBITER_INSTALL_ROOT 'program-backups') -Directory)
    Assert-Equal 1 $backups.Count 'Previous app retained'
    # Block replacement of metadata after the app swap; original app must be restored.
    $record = Join-Path $env:ARBITER_INSTALL_ROOT 'installed.json'
    $blocked = [IO.File]::Open($record,'Open','Read','Read')
    try {
        Invoke-Installer $old $oldHash -Update
        if ($script:exitCode -eq 0) { throw 'Expected metadata replacement failure.' }
    } finally { $blocked.Dispose() }
    Assert-Equal 'new' ([IO.File]::ReadAllText((Join-Path $app 'pyproject.toml'))) 'Rollback restores installed version'
    Assert-Equal 'private fixture' ([IO.File]::ReadAllText((Join-Path $app 'data/fixture.txt'))) 'Rollback preserves data'
    Write-Host 'PASS: verified update, incorrect checksum refusal, backup and failure rollback.'
} finally {
    foreach ($name in 'ARBITER_INSTALL_ROOT','ARBITER_SKIP_VENV','ARBITER_SKIP_SHORTCUT','ARBITER_SOURCE_ZIP_URL','ARBITER_EXPECTED_SHA256') {
        Remove-Item "Env:$name" -ErrorAction SilentlyContinue
    }
    if ((Split-Path $root -Leaf) -match '^arbiter-update-fixture-[0-9a-f]{32}$') {
        Remove-Item -LiteralPath $root -Recurse -Force -ErrorAction SilentlyContinue
    }
}

# Expected non-zero child exits were asserted above; return success for the fixture itself.
exit 0
