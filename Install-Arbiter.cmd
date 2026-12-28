@echo off
setlocal
set "ARBITER_SETUP_SCRIPT=%~f0"
set "ARBITER_SETUP_ARGS=%*"
"%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe" -NoLogo -NoProfile -Command "$source = [IO.File]::ReadAllText($env:ARBITER_SETUP_SCRIPT); & ([scriptblock]::Create(($source -split '(?m)^# Arbiter setup\r?$', 2)[1]))"
set "SETUP_EXIT=%ERRORLEVEL%"
if not "%SETUP_EXIT%"=="0" echo %ARBITER_SETUP_ARGS% | findstr /i /c:"--check-install" /c:"--no-launch" >nul || pause
exit /b %SETUP_EXIT%
# Arbiter setup
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'

$argsList = @()
if ($env:ARBITER_SETUP_ARGS) {
    $argsList = @($env:ARBITER_SETUP_ARGS -split '\s+' | Where-Object { $_ } | ForEach-Object { $_.Trim().ToLowerInvariant() })
}
$checkOnly = ($argsList -contains '--check-install')
$forceUpdate = ($argsList -contains '--update')
$noLaunch = ($argsList -contains '--no-launch')
$unknownArgs = @($argsList | Where-Object { $_ -notin @('--check-install', '--update', '--no-launch') })

$zipUrl = 'https://github.com/test3457890/arbiter/archive/refs/heads/main.zip'
if ($env:ARBITER_SOURCE_ZIP_URL) { $zipUrl = $env:ARBITER_SOURCE_ZIP_URL }

$system = Join-Path $env:SystemRoot 'System32'
$curl = Join-Path $system 'curl.exe'
$tar = Join-Path $system 'tar.exe'

$install = Join-Path $env:LOCALAPPDATA 'Arbiter'
if ($env:ARBITER_INSTALL_ROOT) { $install = [IO.Path]::GetFullPath($env:ARBITER_INSTALL_ROOT) }
$appDir = Join-Path $install 'app'
$ready = Join-Path $install 'installed.json'

$requiredFiles = @(
    'pyproject.toml',
    'START HERE Arbiter.bat',
    'src\arbiter\cli.py',
    'src\arbiter\ui\server.py',
    'src\arbiter\ui\index.html'
)

function Invoke-Checked($command, $arguments) {
    & $command @arguments
    if ($LASTEXITCODE -ne 0) {
        throw "$(Split-Path $command -Leaf) failed (exit code $LASTEXITCODE)."
    }
}

function Test-InstalledApp($rootDir) {
    foreach ($rel in $requiredFiles) {
        $full = Join-Path $rootDir $rel
        if (-not (Test-Path -LiteralPath $full -PathType Leaf)) {
            throw "Installed Arbiter is missing required file: $rel"
        }
    }
}

function Ensure-Venv($rootDir) {
    $venvPy = Join-Path $rootDir '.venv\Scripts\python.exe'
    if (-not (Test-Path -LiteralPath $venvPy -PathType Leaf)) {
        $pyLauncher = Get-Command py -ErrorAction SilentlyContinue
        $pyExe = Get-Command python -ErrorAction SilentlyContinue
        if ($pyLauncher) {
            Write-Host 'Creating Python 3.12 virtual environment...'
            & py -3.12 -m venv (Join-Path $rootDir '.venv')
            if ($LASTEXITCODE -ne 0) {
                & py -m venv (Join-Path $rootDir '.venv')
            }
        } elseif ($pyExe) {
            Write-Host 'Creating Python virtual environment...'
            & python -m venv (Join-Path $rootDir '.venv')
        } else {
            Write-Host 'Python 3.12+ not found on PATH. Install Python 3.12+ and rerun Install-Arbiter.cmd --update.'
            return
        }
    }
    if (Test-Path -LiteralPath $venvPy -PathType Leaf) {
        Write-Host 'Installing Arbiter package into .venv...'
        & $venvPy -m pip install --quiet -e $rootDir
        if ($LASTEXITCODE -ne 0) {
            throw "pip install failed (exit code $LASTEXITCODE)."
        }
    }
}

$lock = $null
$stage = $null
$backupDir = $null
$keepStage = $false
$committed = $false
$status = 0

try {
    if ($unknownArgs.Count -gt 0) {
        throw "Unknown setup option(s): $($unknownArgs -join ', '). Supported: --check-install, --update, --no-launch"
    }
    if (-not (Test-Path -LiteralPath $curl -PathType Leaf)) {
        throw 'Windows built-in curl.exe was not found (Windows 10 1803+ or Windows 11 required).'
    }
    if (-not (Test-Path -LiteralPath $tar -PathType Leaf)) {
        throw 'Windows built-in tar.exe was not found (Windows 10 1803+ or Windows 11 required).'
    }

    [IO.Directory]::CreateDirectory($install) | Out-Null
    $lock = [IO.File]::Open((Join-Path $install 'setup.lock'), 'OpenOrCreate', 'ReadWrite', 'None')

    # A terminated previous update may have left the original app in its staging directory.
    $interrupted = @(Get-ChildItem -LiteralPath $install -Directory -Filter 'setup-*' | Where-Object {
        Test-Path -LiteralPath (Join-Path $_.FullName 'previous-app') -PathType Container
    })
    if ($interrupted.Count) { throw "A prior update has a recoverable backup. Inspect $($interrupted[0].FullName) before continuing." }

    if ($checkOnly) {
        if (-not (Test-Path -LiteralPath $ready -PathType Leaf)) {
            throw "Arbiter is not installed at: $install"
        }
        Test-InstalledApp $appDir
        Write-Host "OK: Arbiter install verified at $appDir"
    } else {
        $needsInstall = $forceUpdate -or (-not (Test-Path -LiteralPath $ready -PathType Leaf)) -or (-not (Test-Path -LiteralPath $appDir -PathType Container))
        if ($needsInstall) {
            $expected = ([string]$env:ARBITER_EXPECTED_SHA256).Trim().ToLowerInvariant()
            if ($expected -and $expected -notmatch '^[0-9a-f]{64}$') { throw 'ARBITER_EXPECTED_SHA256 must be a SHA-256 digest.' }
            if ((Test-Path -LiteralPath $appDir -PathType Container) -and -not $expected) {
                throw 'Updating an existing installation requires an independently trusted archive SHA-256 in ARBITER_EXPECTED_SHA256. Use a reviewed package or source checkout.'
            }
            if (-not $expected) {
                if ((Read-Host 'This initial development archive is not independently signed or verified. Type INSTALL to continue') -cne 'INSTALL') {
                    throw 'Unverified development install declined.'
                }
            }
            $stage = Join-Path $install ('setup-' + [guid]::NewGuid().ToString('N').Substring(0, 8))
            [IO.Directory]::CreateDirectory($stage) | Out-Null
            $archive = Join-Path $stage 'arbiter-main.zip'
            $unpack = Join-Path $stage 'unpacked'
            [IO.Directory]::CreateDirectory($unpack) | Out-Null

            Write-Host 'Downloading Arbiter from GitHub...'
            Invoke-Checked $curl @(
                '--fail', '--location', '--silent', '--show-error',
                '--retry', '2', '--connect-timeout', '20', '--max-time', '180',
                '--output', $archive, $zipUrl
            )

            $digest = [Security.Cryptography.SHA256]::Create()
            $stream = [IO.File]::OpenRead($archive)
            try {
                $zipSha256 = [BitConverter]::ToString($digest.ComputeHash($stream)).Replace('-', '').ToLowerInvariant()
            } finally {
                $stream.Dispose()
                $digest.Dispose()
            }

            if ($expected -and $zipSha256 -cne $expected) {
                throw 'Archive SHA-256 does not match the trusted expected digest. Nothing was extracted.'
            }
            if ($expected) { Write-Host 'Archive matched the expected SHA-256.' }
            else { Write-Warning 'Archive fingerprint recorded only; independent integrity was not verified.' }

            Write-Host 'Extracting package...'
            Invoke-Checked $tar @('-xf', $archive, '-C', $unpack)

            $extractedDirs = @(Get-ChildItem -LiteralPath $unpack -Directory)
            if ($extractedDirs.Count -ne 1) {
                throw "Expected one root directory inside archive, found $($extractedDirs.Count)."
            }
            $stagedApp = $extractedDirs[0].FullName
            Test-InstalledApp $stagedApp

            # Preserve keys, logs, local policies, and virtual environment on update
            $preserveDirs = @('data', '.venv')
            $preserveConfigFiles = @('scope.yaml', 'actions.yaml', 'airlock.yaml')
            if (Test-Path -LiteralPath $appDir -PathType Container) {
                foreach ($sub in $preserveDirs) {
                    $existingSub = Join-Path $appDir $sub
                    if (Test-Path -LiteralPath $existingSub -PathType Container) {
                        Copy-Item -LiteralPath $existingSub -Destination (Join-Path $stagedApp $sub) -Recurse -Force
                    }
                }
                foreach ($cfgFile in $preserveConfigFiles) {
                    $existingCfg = Join-Path (Join-Path $appDir 'config') $cfgFile
                    if (Test-Path -LiteralPath $existingCfg -PathType Leaf) {
                        Copy-Item -LiteralPath $existingCfg -Destination (Join-Path (Join-Path $stagedApp 'config') $cfgFile) -Force
                    }
                }
                $backupDir = Join-Path $stage 'previous-app'
                [IO.Directory]::Move($appDir, $backupDir)
            }

            [IO.Directory]::Move($stagedApp, $appDir)
            Test-InstalledApp $appDir
            if (-not $env:ARBITER_SKIP_VENV) {
                Ensure-Venv $appDir
            }

            $meta = @{
                source_url   = $zipUrl
                zip_sha256   = $zipSha256
                integrity_verified = [bool]$expected
                installed_at = (Get-Date).ToUniversalTime().ToString('o')
                app_dir      = $appDir
            } | ConvertTo-Json -Depth 3
            $newMeta = Join-Path $stage 'installed.new.json'
            [IO.File]::WriteAllText($newMeta, $meta)
            if ([IO.File]::Exists($ready)) { [IO.File]::Replace($newMeta, $ready, [NullString]::Value) }
            else { [IO.File]::Move($newMeta, $ready) }
            $committed = $true
            if ($backupDir -and (Test-Path -LiteralPath $backupDir)) {
                $history = Join-Path $install 'program-backups'
                [IO.Directory]::CreateDirectory($history) | Out-Null
                $destination = Join-Path $history ('backup-' + [guid]::NewGuid().ToString('N'))
                try { [IO.Directory]::Move($backupDir, $destination); Write-Host "Previous installation: $destination" }
                catch { $keepStage = $true; Write-Warning "Previous installation retained in $backupDir." }
            }
            Write-Host "Installed Arbiter to $appDir (ZIP SHA-256: $zipSha256)"
        } else {
            Test-InstalledApp $appDir
            Write-Host "Arbiter is already installed at $appDir"
        }

        if (-not $env:ARBITER_SKIP_SHORTCUT) {
            $programs = [Environment]::GetFolderPath('Programs')
            $desktop = [Environment]::GetFolderPath('Desktop')
            $shell = New-Object -ComObject WScript.Shell
            $venvPyw = Join-Path $appDir '.venv\Scripts\pythonw.exe'
            foreach ($dir in @($programs, $desktop)) {
                $shortcutPath = Join-Path $dir 'Arbiter.lnk'
                $shortcut = $shell.CreateShortcut($shortcutPath)
                if (Test-Path -LiteralPath $venvPyw -PathType Leaf) {
                    $shortcut.TargetPath = $venvPyw
                    $shortcut.Arguments = '-m arbiter ui'
                } else {
                    $shortcut.TargetPath = (Join-Path $appDir 'START HERE Arbiter.bat')
                    $shortcut.Arguments = ''
                }
                $shortcut.WorkingDirectory = $appDir
                $shortcut.Description = 'Arbiter Local Control Plane (dynamic port, no terminal window)'
                $shortcut.Save()
            }
            Write-Host 'Shortcuts ready in Start Menu and Desktop (windowless app launch).'
        }

        if (-not $noLaunch) {
            $venvPyw = Join-Path $appDir '.venv\Scripts\pythonw.exe'
            Write-Host 'Launching Arbiter Local Control Plane...'
            if (Test-Path -LiteralPath $venvPyw -PathType Leaf) {
                Start-Process -FilePath $venvPyw -ArgumentList '-m', 'arbiter', 'ui' -WorkingDirectory $appDir
            } else {
                $launcher = Join-Path $appDir 'START HERE Arbiter.bat'
                Start-Process -FilePath $launcher -WorkingDirectory $appDir -WindowStyle Hidden
            }
        }
    }
} catch {
    if (-not $committed -and $backupDir -and (Test-Path -LiteralPath $backupDir)) {
        try {
            if (Test-Path -LiteralPath $appDir) {
                [IO.Directory]::Move($appDir, (Join-Path $stage 'failed-app'))
            }
            [IO.Directory]::Move($backupDir, $appDir)
            Write-Warning 'Restored the previous installation after a failed update.'
        } catch {
            $keepStage = $true
            Write-Warning "Automatic recovery could not finish. Original backup retained at $backupDir. Do not start the app until restored."
        }
    }
    [Console]::Error.WriteLine($_.Exception.Message)
    [Console]::Error.WriteLine('Setup did not finish. Resolve the error above and run setup again.')
    $status = 1
} finally {
    if (-not $keepStage -and $stage -and (Split-Path -LiteralPath $stage) -eq $install -and (Test-Path -LiteralPath $stage)) {
        Remove-Item -LiteralPath $stage -Recurse -Force -ErrorAction SilentlyContinue
    }
    if ($lock) { $lock.Dispose() }
}
exit $status
