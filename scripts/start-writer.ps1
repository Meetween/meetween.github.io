# Context: A first-time writer may not have Python or its environment tool.
# What it does: Update the writer, obtain a verified uv release, then hand setup
# to the Python package.
# Purpose: Opening the launcher prepares the writer without administrator access,
# and writers always use the current version without typing Git commands.
$ErrorActionPreference = 'Stop'

function Update-Writer([string]$repoRoot) {
    # Only an ordinary clone on main is updated; maintainers on other branches
    # and folders with local edits are left untouched.
    if ($env:MEETWEEN_WRITER_UPDATED) { return $false }
    if (-not (Test-Path (Join-Path $repoRoot '.git'))) { return $false }
    if (-not (Get-Command git -ErrorAction SilentlyContinue)) { return $false }
    # Windows PowerShell turns Git's progress output into errors under 'Stop'.
    $ErrorActionPreference = 'Continue'
    $branch = (& git -C $repoRoot symbolic-ref --quiet --short HEAD 2>$null)
    if ($LASTEXITCODE -ne 0) { return $false }
    if ($branch -ne 'main') {
        Write-Host "Using branch $branch; automatic update skipped."
        return $false
    }
    & git -C $repoRoot diff --quiet HEAD -- 2>$null
    if ($LASTEXITCODE -ne 0) {
        Write-Host 'Files in the writer folder were changed on this computer; automatic update skipped.'
        return $false
    }
    Write-Host 'Checking for writer updates...'
    $before = (& git -C $repoRoot rev-parse HEAD)
    $env:GIT_TERMINAL_PROMPT = '0'
    & git -C $repoRoot -c http.lowSpeedLimit=1000 -c http.lowSpeedTime=20 pull --ff-only --quiet origin main *> $null
    if ($LASTEXITCODE -ne 0) {
        Write-Host 'Could not check for updates. Continuing with the version on this computer.'
        return $false
    }
    $after = (& git -C $repoRoot rev-parse HEAD)
    return ($before -ne $after)
}

try {
    $repoRoot = Split-Path -Parent $PSScriptRoot
    if (Update-Writer $repoRoot) {
        # Run the updated launcher; PowerShell has already parsed this file.
        Write-Host 'The writer was updated.'
        $env:MEETWEEN_WRITER_UPDATED = '1'
        & powershell.exe -NoProfile -ExecutionPolicy Bypass -File $PSCommandPath @args
        exit $LASTEXITCODE
    }
    $toolRoot = $env:MEETWEEN_WRITER_TOOL_DIR
    if (-not $toolRoot) { $toolRoot = Join-Path $env:LOCALAPPDATA 'MeetweenWriter\tools' }
    $env:MEETWEEN_WRITER_TOOL_DIR = $toolRoot
    $binPath = Join-Path $toolRoot 'bin'
    New-Item -ItemType Directory -Path $binPath -Force | Out-Null
    $env:PATH = "$binPath;$env:PATH"
    [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
    $uvVersion = (Get-Content (Join-Path $PSScriptRoot 'uv-version') -Raw).Trim()
    if (-not (Get-Command uv -ErrorAction SilentlyContinue)) {
        Write-Host 'First-time setup: downloading uv, which prepares Python and the writer.'
        $architecture = $env:PROCESSOR_ARCHITEW6432
        if (-not $architecture) { $architecture = $env:PROCESSOR_ARCHITECTURE }
        switch ($architecture) {
            'ARM64' { $target = 'aarch64-pc-windows-msvc' }
            'AMD64' { $target = 'x86_64-pc-windows-msvc' }
            default { throw 'The writer requires a 64-bit Windows computer. Ask your technical contact for help.' }
        }
        $workDir = Join-Path ([IO.Path]::GetTempPath()) ([Guid]::NewGuid().ToString())
        New-Item -ItemType Directory -Path $workDir | Out-Null
        try {
            $archive = "uv-$target.zip"
            $release = "https://github.com/astral-sh/uv/releases/download/$uvVersion"
            $archivePath = Join-Path $workDir $archive
            $checksumPath = Join-Path $workDir 'checksum'
            Invoke-WebRequest -UseBasicParsing -Uri "$release/$archive" -OutFile $archivePath
            Invoke-WebRequest -UseBasicParsing -Uri "$release/$archive.sha256" -OutFile $checksumPath
            $expected = ((Get-Content $checksumPath -Raw).Trim() -split '\s+')[0]
            $actual = (Get-FileHash $archivePath -Algorithm SHA256).Hash
            if ($actual -ne $expected) { throw 'The uv download failed verification. Check your connection and try again.' }
            Expand-Archive -Path $archivePath -DestinationPath (Join-Path $workDir 'unpacked')
            $uvFile = Get-ChildItem (Join-Path $workDir 'unpacked') -Recurse -Filter uv.exe | Select-Object -First 1
            if (-not $uvFile) { throw 'The uv download did not contain the expected program.' }
            Copy-Item $uvFile.FullName (Join-Path $binPath 'uv.exe') -Force
        } finally { Remove-Item $workDir -Recurse -Force }
    }
    & uv --version
    if ($LASTEXITCODE -ne 0) { throw 'uv is installed but could not start. Send the message above to your technical contact.' }
    Write-Host 'Preparing the writer. The first launch may take a few minutes.'
    Set-Location $repoRoot
    & uv run --locked --no-dev meetween-setup @args
    exit $LASTEXITCODE
} catch {
    Write-Host "`nSetup could not finish: $($_.Exception.Message)" -ForegroundColor Red
    Write-Host 'Check your internet connection and try again. If this continues, send this message to your technical contact.'
    exit 1
}
