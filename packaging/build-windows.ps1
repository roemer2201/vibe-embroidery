<#
.SYNOPSIS
    Builds the Windows package of Vibe Embroidery.

.DESCRIPTION
    Creates a zip archive with the program, Python, Qt and all other libraries.
    It runs from any folder and needs no installation.

    All results and temporary files stay below the output directory and the
    directory "build" of the project; both are ignored by git.

    Program flow:
      1. Resolve the settings and check that uv is present.
      2. Create a Python environment with exactly the versions in uv.lock.
      3. Create the icon, collect the license texts, run PyInstaller.
      4. Try the bundle: create files, open the window, look for its log.
      5. Pack the bundle as zip archive.

.PARAMETER OutputDirectory
    Directory for the package.
    Env: BUILD_WINDOWS_OUTPUT   Default: packaging\out

.PARAMETER Silent
    Only show errors.
    Env: BUILD_WINDOWS_SILENT=1   Default: off

.PARAMETER Verbose
    Built-in common parameter; shows additional details.

.EXAMPLE
    .\packaging\build-windows.ps1

.EXAMPLE
    .\packaging\build-windows.ps1 -OutputDirectory D:\Packages -Verbose

.NOTES
    Version: 1.1.0  (2026-12-25)

    Precedence for every parameter: command line > environment variable >
    built-in default.

    Needed tool: uv (https://docs.astral.sh/uv/)

    TODO(logging): messages only go to the console. Event log output is left
    out on purpose until it is decided how logging should look.
#>
[CmdletBinding()]
param(
    [string]$OutputDirectory = $(
        if ($Env:BUILD_WINDOWS_OUTPUT) { $Env:BUILD_WINDOWS_OUTPUT }
        else { Join-Path $PSScriptRoot 'out' }
    ),

    [Alias('s')]
    [switch]$Silent = $($Env:BUILD_WINDOWS_SILENT -eq '1')
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

# Silent and verbose are mutually exclusive.
if ($Silent -and $PSBoundParameters.ContainsKey('Verbose')) {
    [Console]::Error.WriteLine('build-windows.ps1: -Silent and -Verbose are mutually exclusive')
    exit 2
}

$name = 'vibe-embroidery'
$root = Split-Path -Parent $PSScriptRoot
$work = Join-Path $OutputDirectory 'work'
$bundle = Join-Path $root "build\dist\$name"

# Status messages, suppressed with -Silent.
function Write-Status {
    param([Parameter(Mandatory)][string]$Message)
    if (-not $Silent) { Write-Output $Message }
}

# Runs a program and stops if it fails. PowerShell itself ignores the exit status of
# programs. Their output stays visible, because it names the reason best.
function Invoke-Tool {
    param(
        [Parameter(Mandatory)][string]$Program,
        [string[]]$Arguments = @()
    )
    Write-Verbose "$Program $($Arguments -join ' ')"
    & $Program @Arguments | Out-Host
    if ($LASTEXITCODE -ne 0) {
        throw "$Program ended with status $LASTEXITCODE"
    }
}

# The version has a single source, the Python package.
function Get-Version {
    $source = Join-Path $root 'src\vibe_embroidery\__init__.py'
    $match = Select-String -LiteralPath $source -Pattern '^__version__ = "(.+)"$'
    if (-not $match) { throw "No version found in $source" }
    return $match.Matches[0].Groups[1].Value
}

# The environment is separate from the one used for development. "--frozen" takes
# exactly the versions of uv.lock, so every build has the same content.
function New-Bundle {
    if (-not (Get-Command uv -ErrorAction SilentlyContinue)) {
        throw 'Required tool not found: uv (https://docs.astral.sh/uv/)'
    }
    Write-Status 'bundle: preparing the Python environment'
    $Env:UV_PROJECT_ENVIRONMENT = Join-Path $work 'venv'
    $Env:UV_PYTHON = '3.12'
    $Env:UV_PYTHON_PREFERENCE = 'only-managed'
    Invoke-Tool uv @('sync', '--project', $root, '--frozen', '--no-dev', '--group', 'build')
    $python = Join-Path $work 'venv\Scripts\python.exe'

    Write-Status 'bundle: creating the icon and collecting license texts'
    Invoke-Tool $python @((Join-Path $root 'packaging\make_icon.py'))
    Invoke-Tool $python @((Join-Path $root 'packaging\collect_licenses.py'))

    Write-Status 'bundle: running PyInstaller'
    Invoke-Tool $python @(
        '-m', 'PyInstaller', (Join-Path $root "packaging\$name.spec"),
        '--noconfirm', '--clean', '--log-level', 'WARN',
        '--distpath', (Join-Path $root 'build\dist'),
        '--workpath', (Join-Path $root 'build\work')
    )
}

# A bundle may lack modules that are only missed at run time. Therefore both programs
# have to do real work, with settings that do not touch the user's.
function Test-Bundle {
    Write-Status 'bundle: trying the programs'
    $place = Join-Path $work 'try'
    New-Item -ItemType Directory -Force -Path (Join-Path $place 'config') | Out-Null
    $Env:VIBE_EMBROIDERY_CONFIG_DIR = Join-Path $place 'config'
    $files = 'a.jef', 'a.dst', 'a.vemb', 'a.png', 'a.pdf' | ForEach-Object { Join-Path $place $_ }
    $cli = Join-Path $bundle "$name-cli.exe"
    Invoke-Tool $cli (@('monogram', 'ABC') + $files)
    Invoke-Tool $cli @('check', $files[0])

    # A window program returns at once, so its end has to be awaited explicitly.
    $picture = Join-Path $OutputDirectory 'window-windows.png'
    $process = Start-Process -FilePath (Join-Path $bundle "$name.exe") -PassThru -Wait `
        -ArgumentList @('--self-test', "`"$picture`"")
    if ($process.ExitCode -ne 0 -or -not (Test-Path -LiteralPath $picture)) {
        throw "The graphical program did not open its window (status $($process.ExitCode))"
    }
    # The program has no console, so the log is the only place for its messages.
    $log = Join-Path $place 'config\logs\*.log'
    if (-not (Select-String -Path $log -Pattern 'end, status 0' -Quiet)) {
        throw 'The graphical program did not write its log'
    }
    Remove-Item Env:\VIBE_EMBROIDERY_CONFIG_DIR
}

# Pack the bundle with its folder, so that unpacking leaves no loose files.
function New-Archive {
    param([Parameter(Mandatory)][string]$Version)
    $archive = Join-Path $OutputDirectory "$name-$Version-windows-x86_64.zip"
    Write-Status "zip: packing $archive"
    if (Test-Path -LiteralPath $archive) { Remove-Item -LiteralPath $archive }
    Add-Type -AssemblyName System.IO.Compression.FileSystem
    [System.IO.Compression.ZipFile]::CreateFromDirectory(
        $bundle, $archive, [System.IO.Compression.CompressionLevel]::Optimal, $true
    )
    Write-Status ('finished: {0} ({1:N0} MB)' -f $archive, ((Get-Item $archive).Length / 1MB))
}

try {
    New-Item -ItemType Directory -Force -Path $work | Out-Null
    $OutputDirectory = (Resolve-Path -LiteralPath $OutputDirectory).Path
    $work = Join-Path $OutputDirectory 'work'
    $version = Get-Version
    Write-Verbose "version $version, output $OutputDirectory"
    New-Bundle
    Test-Bundle
    New-Archive -Version $version
} catch {
    [Console]::Error.WriteLine("build-windows.ps1: $($_.Exception.Message)")
    exit 1
}
