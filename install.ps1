# Talent Search installer for Windows 10/11 (64-bit), Windows PowerShell 5.1 or newer.
#
#   irm https://raw.githubusercontent.com/RogerFlores3113/talent-tracker/main/install.ps1 | iex
#
# It installs the app, then connects Claude Desktop and Codex where they are installed and don't have Talent
# Search yet (it says which), unless -NoConnect. The app itself never connects anything on its own.
#
# Options:  -NoOpen         install but do not open the app
#           -NoConnect      do not connect Claude Desktop or Codex (connect later with the app's Connect button)
#           -Version TAG    install this release (like v0.2.1) instead of the latest one
# With the one-liner, set them first:  $env:TALENT_NO_CONNECT = '1'; $env:TALENT_VERSION = 'v0.2.1'
# Testing:  $env:TALENT_INSTALL_FROM = folder or base URL holding the release files
#           $env:TALENT_INSTALL_DIR  = folder to install into
param([switch]$NoOpen, [switch]$NoConnect, [string]$Version)

$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
try { [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12 } catch { }

$RepoUrl = 'https://github.com/RogerFlores3113/talent-tracker'
if (-not $Version) { $Version = $env:TALENT_VERSION }
if ($env:TALENT_NO_CONNECT -in @('1', 'yes', 'true')) { $NoConnect = [switch]$true }
$BaseUrl = "$RepoUrl/releases/latest/download"
$Asset = 'TalentSearch-windows.zip'

function Stop-Install([string]$Message) {
    Write-Host ''
    Write-Host 'Talent Search was not installed.' -ForegroundColor Red
    Write-Host $Message
    throw 'TALENT_INSTALL_STOPPED'
}

function Connect-AiApps([string]$Folder) {
    # Connect Claude Desktop and Codex where they are installed and lack Talent Search, and say which.
    if ($NoConnect) {
        Write-Host 'Did not connect any AI app (-NoConnect). Press Connect in Talent Search when you want to.'
        return $false
    }
    Write-Host 'Connecting the AI apps found on this computer (Claude Desktop, Codex). Use -NoConnect to skip this.'
    $console = Join-Path $Folder 'talent-search-mcp.exe'
    $lines = @()
    if (Test-Path -LiteralPath $console) {
        $was = $ErrorActionPreference
        $ErrorActionPreference = 'Continue'
        try { $lines = @(& $console connect-found 2>$null) } catch { $lines = @() }
        finally { $ErrorActionPreference = $was; $global:LASTEXITCODE = 0 }
    }
    if ($lines.Count -eq 0) {
        Write-Host 'Could not connect any AI app from here. Press Connect in Talent Search instead.'
        return $false
    }
    $lines | ForEach-Object { Write-Host $_ }
    return [bool]($lines | Where-Object { $_ -like 'Connected: *' })
}

function Install-TalentSearch {
    if ($Version -and $Version -notmatch '^v?\d+(\.\d+)*\z') {
        Write-Host ''
        Write-Host 'Talent Search was not installed.' -ForegroundColor Red
        Write-Host "Not a release tag: $Version (expected something like v0.2.1)"
        $global:LASTEXITCODE = 2
        return
    }
    if ($Version) { $BaseUrl = "$RepoUrl/releases/download/$Version" }
    $Source = $env:TALENT_INSTALL_FROM
    if (-not $Source) { $Source = $BaseUrl }
    $Override = $env:TALENT_INSTALL_DIR

    if (-not [Environment]::Is64BitOperatingSystem) {
        Write-Host ''
        Write-Host 'Talent Search was not installed.' -ForegroundColor Red
        Write-Host 'Talent Search is only built for 64-bit Windows.'
        $global:LASTEXITCODE = 1
        return
    }

    if ($Override) { $Target = $Override } else { $Target = Join-Path $env:LOCALAPPDATA 'Programs\Talent Search' }

    $Work = Join-Path ([IO.Path]::GetTempPath()) ('talent-install-' + [Guid]::NewGuid().ToString('N'))
    New-Item -ItemType Directory -Path $Work | Out-Null

    try {
        function Get-ReleaseFile([string]$Name, [string]$Dest) {
            if ($Source -match '^https?://') {
                Invoke-WebRequest -UseBasicParsing -Uri ($Source.TrimEnd('/') + '/' + $Name) -OutFile $Dest
            } else {
                $local = Join-Path $Source $Name
                if (-not (Test-Path -LiteralPath $local)) { throw "Missing $local" }
                Copy-Item -LiteralPath $local -Destination $Dest
            }
        }

        if ($Version) { Write-Host "Installing Talent Search $Version..." } else { Write-Host 'Installing Talent Search...' }
        Write-Host "Downloading $Asset"
        $zip = Join-Path $Work $Asset
        $sums = Join-Path $Work 'SHA256SUMS.txt'
        try { Get-ReleaseFile $Asset $zip } catch { Stop-Install "Could not download $Asset. Check your internet connection and try again." }
        try { Get-ReleaseFile 'SHA256SUMS.txt' $sums } catch { Stop-Install 'Could not download SHA256SUMS.txt, so the download cannot be checked. Check your internet connection and try again.' }

        Write-Host 'Checking the download'
        $actual = (Get-FileHash -Algorithm SHA256 -LiteralPath $zip).Hash.ToLower()
        $expected = $null
        foreach ($line in Get-Content -LiteralPath $sums) {
            $parts = $line.Trim() -split '\s+', 2
            if ($parts.Count -eq 2 -and $parts[1].TrimStart('*') -eq $Asset) { $expected = $parts[0].ToLower(); break }
        }
        if (-not $expected) { Stop-Install "SHA256SUMS.txt does not list $Asset, so the download cannot be checked." }
        if ($actual -ne $expected) {
            Stop-Install "The download does not match its checksum, so it was not installed. Expected $expected but got $actual. Try again later, and tell the Talent Search maintainer if it keeps happening."
        }
        Write-Host 'Download verified'

        $unpacked = Join-Path $Work 'unpacked'
        Expand-Archive -LiteralPath $zip -DestinationPath $unpacked -Force
        $inner = Join-Path $unpacked 'Talent Search'
        if (-not (Test-Path -LiteralPath (Join-Path $inner 'Talent Search.exe'))) {
            Stop-Install 'The download did not contain Talent Search.exe.'
        }

        $upgrade = $false
        # Stop a running copy that lives in the install folder.
        if (Test-Path -LiteralPath $Target) {
            $full = [IO.Path]::GetFullPath($Target).TrimEnd('\') + '\'
            $running = @(Get-Process -ErrorAction SilentlyContinue | Where-Object {
                $_.ProcessName -in @('Talent Search', 'talent-search-mcp') -and $_.Path -and $_.Path.StartsWith($full, [StringComparison]::OrdinalIgnoreCase)
            })
            if ($running.Count -gt 0) {
                Write-Host 'Closing Talent Search so it can be updated. Your candidates and settings are stored elsewhere and are kept.'
                $running | Stop-Process -Force
                Start-Sleep -Seconds 2
            }
            $upgrade = $true
            Write-Host 'Replacing the existing copy. Your candidates and settings are kept.'
            # Windows can't delete a folder a process is standing in, and the app's Update button starts this script
            # inside the app's folder: step out (both PowerShell's location and the process's) while replacing it.
            $wasLocation = (Get-Location).Path
            $wasDirectory = [Environment]::CurrentDirectory
            Set-Location -LiteralPath $env:TEMP
            [Environment]::CurrentDirectory = $env:TEMP
            $removed = $false
            for ($try = 0; $try -lt 10 -and -not $removed; $try++) {  # a just-closed app can hold its files a moment
                try { Remove-Item -LiteralPath $Target -Recurse -Force; $removed = $true } catch { Start-Sleep -Seconds 1 }
            }
            if (Test-Path -LiteralPath $wasLocation) { Set-Location -LiteralPath $wasLocation }
            if (Test-Path -LiteralPath $wasDirectory) { [Environment]::CurrentDirectory = $wasDirectory }
            if (-not $removed) {
                Stop-Install "Could not replace $Target. Please close Talent Search and try again. Your data is safe."
            }
        }

        New-Item -ItemType Directory -Path $Target -Force | Out-Null
        Copy-Item -Path (Join-Path $inner '*') -Destination $Target -Recurse -Force
        $exe = Join-Path $Target 'Talent Search.exe'
        Write-Host "Installed to $Target"

        if (-not $Override) {
            try {
                $programs = Join-Path ([Environment]::GetFolderPath('Programs')) 'Talent Search.lnk'
                $shell = New-Object -ComObject WScript.Shell
                $lnk = $shell.CreateShortcut($programs)
                $lnk.TargetPath = $exe
                $lnk.WorkingDirectory = $Target
                $lnk.Save()
                Write-Host 'Added Talent Search to your Start menu'
            } catch {
                Write-Host 'Could not add a Start menu shortcut. You can still open Talent Search from its folder.'
            }
        }

        $justConnected = Connect-AiApps $Target

        Write-Host ''
        Write-Host 'Done. Your candidates and settings live in their own folder and are never touched by installs or updates.'
        Write-Host 'Talent Search is in your Start menu.'
        $cfg = Join-Path $env:APPDATA 'Claude\claude_desktop_config.json'
        $connected = $upgrade -and (Test-Path -LiteralPath $cfg) -and (Select-String -LiteralPath $cfg -SimpleMatch 'talent-search' -Quiet)
        if (-not $NoOpen) {
            Write-Host 'Opening Talent Search'
            Start-Process -FilePath $exe -WorkingDirectory $Target
            Write-Host 'Talent Search should now be open in your web browser.'
        }
        if ($justConnected) {
            Write-Host "Its skills come with the connection. To check it, press Test connection on Talent Search's Connect page."
        } elseif ($connected) {
            Write-Host 'Already connected. Restart Claude Desktop to use the new version.'
        } elseif (-not $NoOpen) {
            Write-Host 'Next: press "Connect Claude". Its skills come with the connection.'
        } else {
            Write-Host 'Next: open Talent Search, then press "Connect Claude". Its skills come with the connection.'
        }
        if (-not $justConnected) {
            Write-Host 'Connect Claude quits and reopens Claude Desktop, so save anything you are typing there first.'
        }
    }
    catch {
        if ($_.Exception.Message -ne 'TALENT_INSTALL_STOPPED') {
            Write-Host ''
            Write-Host 'Talent Search was not installed.' -ForegroundColor Red
            Write-Host $_.Exception.Message
        }
        $global:LASTEXITCODE = 1
        return
    }
    finally {
        Remove-Item -LiteralPath $Work -Recurse -Force -ErrorAction SilentlyContinue
    }
}

Install-TalentSearch
