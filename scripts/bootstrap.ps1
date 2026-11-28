# AgentOS installer for Windows. Installs Python, Node.js and Git when they are missing (after asking once),
# gets the code, then runs the AgentOS setup.
#
#   irm https://raw.githubusercontent.com/Shaf2665/agent-company/main/scripts/bootstrap.ps1 | iex
#
# From a copy of the repository, run install.cmd instead. Set AGENTOS_DIR to choose where the code goes
# (default: %USERPROFILE%\agent-company). Works in Windows PowerShell 5.1 and PowerShell 7.

$ErrorActionPreference = 'Stop'
$RepoUrl = 'https://github.com/Shaf2665/agent-company.git'
$SetupArgs = $args

function Say($text) { Write-Host $text }
function Refresh-Path {
    $env:Path = [Environment]::GetEnvironmentVariable('Path', 'Machine') + ';' + [Environment]::GetEnvironmentVariable('Path', 'User')
}

# Returns the command (as an array) that runs Python 3.11+, or $null.
function Find-Python {
    foreach ($cmd in @(@('py', '-3'), @('python'), @('python3'))) {
        if (-not (Get-Command $cmd[0] -ErrorAction SilentlyContinue)) { continue }
        try {
            $rest = @($cmd | Select-Object -Skip 1)
            $out = & $cmd[0] @rest -c "import sys; print(sys.version_info >= (3, 11))" 2>$null
            if ("$out".Trim() -eq 'True') { return ,$cmd }
        } catch { }
    }
    return $null
}

function Test-Node {
    if (-not (Get-Command node -ErrorAction SilentlyContinue)) { return $false }
    try { return [int]((& node --version) -replace '^v', '' -split '\.')[0] -ge 18 } catch { return $false }
}

function Test-Git { return [bool](Get-Command git -ErrorAction SilentlyContinue) }

Say ''
Say 'AgentOS setup'
Say '============='

$missing = @()
if (-not (Find-Python)) { $missing += [pscustomobject]@{ Name = 'Python 3.12'; Id = 'Python.Python.3.12'; Url = 'https://www.python.org/downloads/' } }
if (-not (Test-Node)) { $missing += [pscustomobject]@{ Name = 'Node.js LTS'; Id = 'OpenJS.NodeJS.LTS'; Url = 'https://nodejs.org' } }
if (-not (Test-Git)) { $missing += [pscustomobject]@{ Name = 'Git'; Id = 'Git.Git'; Url = 'https://git-scm.com/download/win' } }

if ($missing.Count -gt 0) {
    Say ''
    Say 'AgentOS needs these programs, which are not installed yet:'
    $missing | ForEach-Object { Say "  - $($_.Name)" }
    if (-not (Get-Command winget -ErrorAction SilentlyContinue)) {
        Say ''
        Say 'winget (the Windows package manager) is not available, so please install them yourself:'
        $missing | ForEach-Object { Say "  $($_.Name): $($_.Url)" }
        Say 'Then run this installer again.'
        return
    }
    $answer = Read-Host 'Install them now with winget? Windows may ask for permission. [Y/n]'
    if ($answer -and $answer.Trim().ToLower() -notin @('y', 'yes')) {
        Say 'Nothing was installed. Install them yourself, then run this installer again:'
        $missing | ForEach-Object { Say "  $($_.Name): $($_.Url)" }
        return
    }
    foreach ($m in $missing) {
        Say "Installing $($m.Name)..."
        & winget install --id $m.Id --exact --silent --accept-source-agreements --accept-package-agreements
        if ($LASTEXITCODE -ne 0 -and $LASTEXITCODE -ne -1978335189) {  # that code means "already installed"
            Say "winget could not install $($m.Name) (exit code $LASTEXITCODE). Install it from $($m.Url), then run this installer again."
            return
        }
    }
    Refresh-Path
}

$python = Find-Python
if (-not $python) {
    Say 'Python was installed but this window cannot see it yet. Close this window, open a new one, and run the installer again.'
    return
}

# Where the code is: this copy of the repository when started from it, else a fresh clone.
$here = if ($PSScriptRoot) { Split-Path -Parent $PSScriptRoot } else { $null }
if ($here -and (Test-Path (Join-Path $here 'install.py'))) {
    $dir = $here
} else {
    $dir = if ($env:AGENTOS_DIR) { $env:AGENTOS_DIR } else { Join-Path $HOME 'agent-company' }
    if (Test-Path (Join-Path $dir '.git')) {
        Say "Updating the copy in $dir..."
        & git -C $dir pull --ff-only
    } else {
        Say "Downloading AgentOS into $dir..."
        & git clone --depth 1 $RepoUrl $dir
        if ($LASTEXITCODE -ne 0) { Say 'Downloading failed. Check your internet connection and try again.'; return }
    }
}

$rest = @($python | Select-Object -Skip 1)
& $python[0] @rest (Join-Path $dir 'install.py') install @SetupArgs
