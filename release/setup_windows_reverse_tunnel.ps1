[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)]
    [string]$ServerHost,

    [string]$ServerUser = "root",

    [int]$RemotePort = 2224,

    [string]$RemoteBindAddress = "127.0.0.1",

    [int]$LocalPort = 22,

    [string]$TunnelAlias,

    [string]$ServerBackAlias,

    [string]$TunnelKeyPath,

    [string]$ServerBackKeyName = "id_ed25519_windows_back",

    [string]$BootstrapIdentityFile,

    [string]$LogPath,

    [switch]$AlreadyElevated,

    [switch]$SkipServerBootstrap,

    [switch]$SkipAutoStart,

    [switch]$ForceRestartTunnel
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"
$script:TranscriptStarted = $false

trap {
    $caughtError = $_
    if ($script:TranscriptStarted) {
        try {
            Stop-Transcript | Out-Null
        }
        catch {
        }
        $script:TranscriptStarted = $false
    }

    Write-Error -ErrorRecord $caughtError
    throw $caughtError
}

function Write-Step {
    param([string]$Message)
    Write-Host "==> $Message" -ForegroundColor Cyan
}

function Write-Warn {
    param([string]$Message)
    Write-Host "WARN: $Message" -ForegroundColor Yellow
}

function Write-Ok {
    param([string]$Message)
    Write-Host "OK: $Message" -ForegroundColor Green
}

function Test-IsAdmin {
    $identity = [Security.Principal.WindowsIdentity]::GetCurrent()
    $principal = New-Object Security.Principal.WindowsPrincipal($identity)
    return $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
}

function Assert-Admin {
    if (-not (Test-IsAdmin)) {
        throw "Run this script from an elevated PowerShell window (Run as Administrator)."
    }
}

function Start-ElevatedSelf {
    if (-not $PSCommandPath) {
        throw "Cannot auto-elevate because PSCommandPath is empty."
    }

    $argumentList = @(
        "-NoProfile"
        "-ExecutionPolicy"
        "Bypass"
        "-File"
        "`"$PSCommandPath`""
    )

    foreach ($entry in $PSBoundParameters.GetEnumerator()) {
        if ($entry.Key -eq "AlreadyElevated") {
            continue
        }

        if ($entry.Value -is [switch]) {
            if ($entry.Value.IsPresent) {
                $argumentList += "-$($entry.Key)"
            }
            continue
        }

        if ($null -ne $entry.Value -and "$($entry.Value)" -ne "") {
            $argumentList += "-$($entry.Key)"
            $argumentList += "$($entry.Value)"
        }
    }

    $argumentList += "-AlreadyElevated"

    try {
        $child = Start-Process `
            -FilePath "powershell.exe" `
            -ArgumentList $argumentList `
            -Verb RunAs `
            -Wait `
            -PassThru
    }
    catch {
        throw "Administrator elevation was required, but the UAC relaunch did not complete. Re-run in an elevated PowerShell window. $($_.Exception.Message)"
    }

    if ($null -ne $child -and $child.ExitCode -ne 0) {
        exit $child.ExitCode
    }

    exit 0
}

function Get-SafeName {
    param([string]$Value)
    $safe = ($Value.ToLowerInvariant() -replace "[^a-z0-9._-]+", "-").Trim("-")
    if ([string]::IsNullOrWhiteSpace($safe)) {
        return "item"
    }
    return $safe
}

function ConvertTo-BashSingleQuoted {
    param([string]$Value)
    if ($null -eq $Value) {
        return ""
    }

    return $Value.Replace("'", "'""'""'")
}

function Ensure-Command {
    param([string]$Name)
    $command = Get-Command $Name -ErrorAction SilentlyContinue
    if (-not $command) {
        throw "Required command not found: $Name"
    }
    return $command.Source
}

function Ensure-WindowsCapabilityInstalled {
    param([string]$CapabilityName)
    $capability = Get-WindowsCapability -Online -Name $CapabilityName
    if ($capability.State -ne "Installed") {
        Write-Step "Installing $CapabilityName"
        Add-WindowsCapability -Online -Name $CapabilityName | Out-Null
    }
    else {
        Write-Ok "$CapabilityName already installed"
    }
}

function Ensure-ServiceRunning {
    param(
        [string]$Name,
        [string]$StartupType = "Automatic"
    )

    $service = Get-Service -Name $Name -ErrorAction Stop
    if ($service.StartType -ne $StartupType) {
        Set-Service -Name $Name -StartupType $StartupType
    }

    if ($service.Status -ne "Running") {
        Start-Service -Name $Name
    }
}

function Ensure-FirewallRule {
    param(
        [string]$DisplayName,
        [int]$Port
    )

    $existing = Get-NetFirewallRule -DisplayName $DisplayName -ErrorAction SilentlyContinue
    if (-not $existing) {
        New-NetFirewallRule `
            -DisplayName $DisplayName `
            -Direction Inbound `
            -Action Allow `
            -Protocol TCP `
            -LocalPort $Port | Out-Null
    }
}

function Ensure-Directory {
    param([string]$Path)
    if (-not (Test-Path -LiteralPath $Path)) {
        New-Item -ItemType Directory -Path $Path -Force | Out-Null
    }
}

function Ensure-SshPublicKeyFile {
    param(
        [Parameter(Mandatory = $true)]
        [string]$PrivateKeyPath,

        [Parameter(Mandatory = $true)]
        [string]$PublicKeyPath,

        [string]$Comment
    )

    if (-not (Test-Path -LiteralPath $PrivateKeyPath)) {
        throw "Private SSH key not found: $PrivateKeyPath"
    }

    if (-not (Test-Path -LiteralPath $PublicKeyPath)) {
        Write-Warn "Public key file is missing. Rebuilding $PublicKeyPath from the private key."
        $derivedPublicKey = (& ssh-keygen.exe -y -f $PrivateKeyPath).Trim()
        if ([string]::IsNullOrWhiteSpace($derivedPublicKey)) {
            throw "Failed to rebuild the public key for $PrivateKeyPath."
        }

        if (-not [string]::IsNullOrWhiteSpace($Comment)) {
            $publicKeyParts = $derivedPublicKey -split "\s+", 3
            if ($publicKeyParts.Count -lt 3) {
                $derivedPublicKey = "$derivedPublicKey $Comment"
            }
        }

        Set-Content -LiteralPath $PublicKeyPath -Value $derivedPublicKey -Encoding Ascii
    }
}

function Ensure-LocalTunnelKeyPair {
    param(
        [Parameter(Mandatory = $true)]
        [string]$PrivateKeyPath,

        [Parameter(Mandatory = $true)]
        [string]$PublicKeyPath,

        [string]$Comment
    )

    if (-not (Test-Path -LiteralPath $PrivateKeyPath) -and (Test-Path -LiteralPath $PublicKeyPath)) {
        Write-Warn "Found a stale public key without the matching private key. Removing $PublicKeyPath before re-creating the key pair."
        Remove-Item -LiteralPath $PublicKeyPath -Force
    }

    if (-not (Test-Path -LiteralPath $PrivateKeyPath)) {
        $sshKeygenExe = Ensure-Command -Name "ssh-keygen.exe"
        $keygenCommandLine = '"' + $sshKeygenExe + '" -q -t ed25519 -f "' + $PrivateKeyPath + '" -N ""'
        if (-not [string]::IsNullOrWhiteSpace($Comment) -and $Comment -notmatch '[\s"]') {
            $keygenCommandLine += ' -C "' + $Comment + '"'
        }

        $keygenOutput = & cmd.exe /d /c $keygenCommandLine 2>&1
        $keygenExitCode = $LASTEXITCODE

        if ($keygenExitCode -ne 0 -or -not (Test-Path -LiteralPath $PrivateKeyPath)) {
            $renderedOutput = if ($keygenOutput) { ($keygenOutput | Out-String).Trim() } else { "(ssh-keygen produced no output)" }
            throw "ssh-keygen failed to create $PrivateKeyPath (exit code $keygenExitCode). Command: $keygenCommandLine Output: $renderedOutput"
        }
    }

    Ensure-SshPublicKeyFile -PrivateKeyPath $PrivateKeyPath -PublicKeyPath $PublicKeyPath -Comment $Comment
}

function Add-LineIfMissing {
    param(
        [string]$Path,
        [string]$Line
    )

    if ([string]::IsNullOrWhiteSpace($Line)) {
        throw "Refusing to add an empty line to $Path"
    }

    $existing = if (Test-Path -LiteralPath $Path) {
        [string](Get-Content -LiteralPath $Path -Raw)
    }
    else {
        ""
    }

    $normalized = $existing -split "`r?`n"
    if ($normalized -contains $Line) {
        return
    }

    $lines = @()
    if ($existing.Length -gt 0) {
        $lines += ($existing.TrimEnd("`r", "`n") -split "`r?`n")
    }
    $lines += $Line
    Set-Content -LiteralPath $Path -Value ($lines -join "`r`n") -Encoding Ascii
}

function Set-ManagedBlock {
    param(
        [string]$Path,
        [string]$Name,
        [string]$Content
    )

    $begin = "# BEGIN codex-managed:$Name"
    $end = "# END codex-managed:$Name"
    $escapedBegin = [regex]::Escape($begin)
    $escapedEnd = [regex]::Escape($end)
    $pattern = "(?ms)^$escapedBegin\r?\n.*?^$escapedEnd\r?\n?"
    $block = @(
        $begin
        $Content.TrimEnd()
        $end
        ""
    ) -join "`r`n"

    $existing = if (Test-Path -LiteralPath $Path) {
        [string](Get-Content -LiteralPath $Path -Raw)
    }
    else {
        ""
    }

    if ([regex]::IsMatch($existing, $pattern)) {
        $updated = [regex]::Replace(
            $existing,
            $pattern,
            [System.Text.RegularExpressions.MatchEvaluator]{
                param($match)
                $block
            },
            1
        )
    }
    else {
        if ($existing.Length -gt 0 -and -not $existing.EndsWith("`n")) {
            $existing += "`r`n"
        }
        $updated = $existing + $block
    }

    $parent = Split-Path -Parent $Path
    if ($parent) {
        Ensure-Directory -Path $parent
    }

    Set-Content -LiteralPath $Path -Value $updated -Encoding Ascii
}

function Get-CurrentUserSid {
    return ([Security.Principal.WindowsIdentity]::GetCurrent()).User.Value
}

function Repair-UserAuthorizedKeysAcl {
    param(
        [string]$DirectoryPath,
        [string]$FilePath
    )

    $sid = Get-CurrentUserSid
    & icacls $DirectoryPath /inheritance:r | Out-Null
    & icacls $DirectoryPath /grant:r "*${sid}:(OI)(CI)F" | Out-Null
    & icacls $FilePath /inheritance:r | Out-Null
    & icacls $FilePath /grant:r "*${sid}:F" | Out-Null
}

function Repair-AdministratorsAuthorizedKeysAcl {
    param([string]$FilePath)

    & icacls $FilePath /inheritance:r | Out-Null
    & icacls $FilePath /grant:r "*S-1-5-18:F" "*S-1-5-32-544:F" | Out-Null
}

function Get-AuthorizedKeysTarget {
    $identity = [Security.Principal.WindowsIdentity]::GetCurrent()
    $principal = New-Object Security.Principal.WindowsPrincipal($identity)
    $isAdminUser = $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)

    if ($isAdminUser) {
        return [pscustomobject]@{
            Path = Join-Path $env:ProgramData "ssh\administrators_authorized_keys"
            Type = "administrators"
        }
    }

    $sshDir = Join-Path $HOME ".ssh"
    return [pscustomobject]@{
        Path = Join-Path $sshDir "authorized_keys"
        Type = "user"
    }
}

function Get-SshProcessForAlias {
    param([string]$Alias)

    Get-CimInstance Win32_Process -Filter "Name = 'ssh.exe'" |
        Where-Object { $_.CommandLine -and $_.CommandLine -match [regex]::Escape($Alias) }
}

function Invoke-Ssh {
    param(
        [string[]]$Arguments,
        [string]$IdentityFile,
        [switch]$AllowFailure
    )

    $sshArgs = @()
    if ($IdentityFile) {
        $sshArgs += @("-i", $IdentityFile, "-o", "IdentitiesOnly=yes")
    }
    $sshArgs += @(
        "-o", "StrictHostKeyChecking=accept-new",
        "-o", "ServerAliveInterval=30",
        "-o", "ServerAliveCountMax=3"
    )
    $sshArgs += $Arguments

    $output = & ssh.exe @sshArgs 2>&1
    $exitCode = $LASTEXITCODE

    if (-not $AllowFailure -and $exitCode -ne 0) {
        $joined = ($output | Out-String).Trim()
        throw "ssh failed with exit code $exitCode`n$joined"
    }

    return [pscustomobject]@{
        ExitCode = $exitCode
        Output = $output
    }
}

function Invoke-ServerBootstrap {
    param(
        [string]$ServerHost,
        [string]$ServerUser,
        [string]$LocalPublicKey,
        [int]$RemotePort,
        [string]$RemoteBindAddress,
        [string]$ServerBackKeyName,
        [string]$ServerBackAlias,
        [string]$WindowsUser,
        [string]$IdentityFile
    )

    $safeLocalPublicKey = ConvertTo-BashSingleQuoted -Value $LocalPublicKey
    $safeServerBackKeyName = ConvertTo-BashSingleQuoted -Value $ServerBackKeyName
    $safeServerBackAlias = ConvertTo-BashSingleQuoted -Value $ServerBackAlias
    $safeWindowsUser = ConvertTo-BashSingleQuoted -Value $WindowsUser
    $safeRemotePort = ConvertTo-BashSingleQuoted -Value "$RemotePort"
    $safeRemoteBindAddress = ConvertTo-BashSingleQuoted -Value $RemoteBindAddress

    $remoteScript = @'
set -euo pipefail

mkdir -p ~/.ssh
chmod 700 ~/.ssh
touch ~/.ssh/authorized_keys
chmod 600 ~/.ssh/authorized_keys
touch ~/.ssh/config
chmod 600 ~/.ssh/config

local_pubkey='__LOCAL_PUBKEY__'
server_back_key_name='__SERVER_BACK_KEY_NAME__'
server_back_alias='__SERVER_BACK_ALIAS__'
windows_user='__WINDOWS_USER__'
remote_port='__REMOTE_PORT__'
remote_bind='__REMOTE_BIND__'

if ! grep -Fqx "$local_pubkey" ~/.ssh/authorized_keys; then
  printf '%s\n' "$local_pubkey" >> ~/.ssh/authorized_keys
fi

if ss -ltn | awk 'NR > 1 { print $4 }' | grep -Eq '(^|[.:])'__REMOTE_PORT__'$'; then
  echo "REMOTE_PORT_IN_USE=__REMOTE_PORT__"
else
  echo "REMOTE_PORT_IN_USE="
fi

if [ ! -f ~/.ssh/$server_back_key_name ]; then
  ssh-keygen -t ed25519 -N '' -f ~/.ssh/$server_back_key_name >/dev/null
fi

tmp_cfg=$(mktemp)
begin="# BEGIN codex-managed:$server_back_alias"
end="# END codex-managed:$server_back_alias"
awk -v begin="$begin" -v end="$end" '
  $0 == begin { skip = 1; next }
  $0 == end { skip = 0; next }
  !skip { print }
' ~/.ssh/config > "$tmp_cfg"
mv "$tmp_cfg" ~/.ssh/config
{
  printf '%s\n' "$begin"
  printf 'Host %s\n' "$server_back_alias"
  printf '  HostName 127.0.0.1\n'
  printf '  Port %s\n' "$remote_port"
  printf '  User %s\n' "$windows_user"
  printf '  IdentityFile ~/.ssh/%s\n' "$server_back_key_name"
  printf '  IdentitiesOnly yes\n'
  printf '  StrictHostKeyChecking accept-new\n'
  printf '%s\n' "$end"
} >> ~/.ssh/config
chmod 600 ~/.ssh/config

echo "__REMOTE_BACK_ALIAS__=$server_back_alias"
echo "__REMOTE_BACK_PUBKEY_BEGIN__"
cat ~/.ssh/$server_back_key_name.pub
echo "__REMOTE_BACK_PUBKEY_END__"
'@
    $remoteScript = $remoteScript.Replace("__LOCAL_PUBKEY__", $safeLocalPublicKey)
    $remoteScript = $remoteScript.Replace("__SERVER_BACK_KEY_NAME__", $safeServerBackKeyName)
    $remoteScript = $remoteScript.Replace("__SERVER_BACK_ALIAS__", $safeServerBackAlias)
    $remoteScript = $remoteScript.Replace("__WINDOWS_USER__", $safeWindowsUser)
    $remoteScript = $remoteScript.Replace("__REMOTE_PORT__", $safeRemotePort)
    $remoteScript = $remoteScript.Replace("__REMOTE_BIND__", $safeRemoteBindAddress)
    $remoteScript = $remoteScript -replace "`r`n", "`n"

    $localTempScriptName = "codex-bootstrap-" + [Guid]::NewGuid().ToString("n") + ".sh"
    $localTempScript = Join-Path ([System.IO.Path]::GetTempPath()) $localTempScriptName
    $remoteTempScript = "/tmp/codex-bootstrap-" + ([Guid]::NewGuid().ToString("n")) + ".sh"
    $utf8NoBom = New-Object System.Text.UTF8Encoding($false)

    try {
        [System.IO.File]::WriteAllText($localTempScript, $remoteScript, $utf8NoBom)

        Push-Location (Split-Path -Parent $localTempScript)
        try {
            $scpArgs = @()
            if ($IdentityFile) {
                $scpArgs += @("-i", $IdentityFile, "-o", "IdentitiesOnly=yes")
            }
            $scpArgs += @(
                "-o", "StrictHostKeyChecking=accept-new",
                "-o", "ServerAliveInterval=30",
                "-o", "ServerAliveCountMax=3",
                $localTempScriptName,
                "${ServerUser}@${ServerHost}:$remoteTempScript"
            )

            $scpOutput = & scp.exe @scpArgs 2>&1
            if ($LASTEXITCODE -ne 0) {
                $joined = ($scpOutput | Out-String).Trim()
                throw "Remote bootstrap upload failed.`n$joined"
            }
        }
        finally {
            Pop-Location
        }

        $sshArgs = @()
        if ($IdentityFile) {
            $sshArgs += @("-i", $IdentityFile, "-o", "IdentitiesOnly=yes")
        }
        $sshArgs += @(
            "-o", "StrictHostKeyChecking=accept-new",
            "-o", "ServerAliveInterval=30",
            "-o", "ServerAliveCountMax=3",
            "$ServerUser@$ServerHost",
            "bash '$remoteTempScript'; rc=`$?; rm -f '$remoteTempScript'; exit `$rc"
        )

        $result = & ssh.exe @sshArgs 2>&1
        if ($LASTEXITCODE -ne 0) {
            $joined = ($result | Out-String).Trim()
            throw "Remote bootstrap failed. If password auth is enabled, re-run the script and enter the server password when prompted.`n$joined"
        }
    }
    finally {
        if (Test-Path -LiteralPath $localTempScript) {
            Remove-Item -LiteralPath $localTempScript -Force -ErrorAction SilentlyContinue
        }
    }

    $joinedOutput = ($result | Out-String)
    $pubKeyMatch = [regex]::Match(
        $joinedOutput,
        "__REMOTE_BACK_PUBKEY_BEGIN__\r?\n(?<key>.*?)\r?\n__REMOTE_BACK_PUBKEY_END__",
        [System.Text.RegularExpressions.RegexOptions]::Singleline
    )
    if (-not $pubKeyMatch.Success) {
        throw "Remote bootstrap did not return the server public key."
    }

    $aliasMatch = [regex]::Match($joinedOutput, "__REMOTE_BACK_ALIAS__=(?<alias>[^\r\n]+)")
    $portInUseMatch = [regex]::Match($joinedOutput, "REMOTE_PORT_IN_USE=(?<value>[^\r\n]*)")

    return [pscustomobject]@{
        ServerBackPublicKey = $pubKeyMatch.Groups["key"].Value.Trim()
        ServerBackAlias = if ($aliasMatch.Success) { $aliasMatch.Groups["alias"].Value.Trim() } else { $ServerBackAlias }
        RemotePortBusy = if ($portInUseMatch.Success) { $portInUseMatch.Groups["value"].Value.Trim() } else { "" }
        RawOutput = $joinedOutput
    }
}

if (-not (Test-IsAdmin)) {
    if ($AlreadyElevated) {
        Assert-Admin
    }

    Start-ElevatedSelf
}

if (-not $LogPath) {
    $LogPath = Join-Path $env:TEMP "setup_windows_reverse_tunnel.log"
}

try {
    Start-Transcript -Path $LogPath -Append -Force | Out-Null
    $script:TranscriptStarted = $true
}
catch {
}

$safeServer = Get-SafeName -Value $ServerHost
if (-not $TunnelAlias) {
    $TunnelAlias = "reverse-$safeServer-$RemotePort"
}
if (-not $ServerBackAlias) {
    $ServerBackAlias = "back-$(Get-SafeName -Value $env:COMPUTERNAME)-$RemotePort"
}
if (-not $TunnelKeyPath) {
    $TunnelKeyPath = Join-Path $HOME ".ssh\id_ed25519_$safeServer`_$RemotePort"
}

$sshDir = Join-Path $HOME ".ssh"
$tunnelKeyPubPath = "$TunnelKeyPath.pub"
$sshConfigPath = Join-Path $sshDir "config"
$startupFolder = [Environment]::GetFolderPath("Startup")
$startupScriptPath = Join-Path $startupFolder "$TunnelAlias.vbs"
$authorizedKeysTarget = Get-AuthorizedKeysTarget

if ($BootstrapIdentityFile -and -not (Test-Path -LiteralPath $BootstrapIdentityFile)) {
    throw "Bootstrap identity file not found: $BootstrapIdentityFile"
}

Write-Step "Checking access to ${ServerHost}:22"
$serverTcpCheck = Test-NetConnection -ComputerName $ServerHost -Port 22 -WarningAction SilentlyContinue
if (-not $serverTcpCheck.TcpTestSucceeded) {
    throw "Cannot reach $ServerHost on TCP port 22."
}
Write-Ok "Server $ServerHost is reachable on TCP 22"

Write-Step "Checking required tools"
Ensure-WindowsCapabilityInstalled -CapabilityName "OpenSSH.Client~~~~0.0.1.0"
Ensure-WindowsCapabilityInstalled -CapabilityName "OpenSSH.Server~~~~0.0.1.0"
Ensure-Command -Name "ssh.exe" | Out-Null
Ensure-Command -Name "scp.exe" | Out-Null
Ensure-Command -Name "sshd.exe" | Out-Null
Ensure-Command -Name "ssh-keygen.exe" | Out-Null

Write-Step "Configuring OpenSSH server"
Ensure-ServiceRunning -Name "sshd" -StartupType "Automatic"
Ensure-FirewallRule -DisplayName "Codex OpenSSH Server TCP 22" -Port 22

$loopbackTest = Test-NetConnection -ComputerName 127.0.0.1 -Port $LocalPort -WarningAction SilentlyContinue
if (-not $loopbackTest.TcpTestSucceeded) {
    throw "OpenSSH server is not reachable on 127.0.0.1:$LocalPort."
}
Write-Ok "Local sshd is listening on 127.0.0.1:$LocalPort"

Write-Step "Preparing local SSH key for the tunnel"
Ensure-Directory -Path $sshDir
$tunnelKeyComment = ""
Ensure-LocalTunnelKeyPair -PrivateKeyPath $TunnelKeyPath -PublicKeyPath $tunnelKeyPubPath -Comment $tunnelKeyComment
Write-Ok "Tunnel key ready: $TunnelKeyPath"

$localTunnelPublicKey = (Get-Content -LiteralPath $tunnelKeyPubPath -Raw).Trim()
$bootstrapResult = $null

if (-not $SkipServerBootstrap) {
    Write-Step "Bootstrapping server-side keys and config"
    if (-not $BootstrapIdentityFile) {
        Write-Warn "Bootstrap SSH key not provided. Enter the SSH password for $ServerUser@$ServerHost when prompted."
    }
    $bootstrapResult = Invoke-ServerBootstrap `
        -ServerHost $ServerHost `
        -ServerUser $ServerUser `
        -LocalPublicKey $localTunnelPublicKey `
        -RemotePort $RemotePort `
        -RemoteBindAddress $RemoteBindAddress `
        -ServerBackKeyName $ServerBackKeyName `
        -ServerBackAlias $ServerBackAlias `
        -WindowsUser $env:USERNAME `
        -IdentityFile $BootstrapIdentityFile

    if ($bootstrapResult.RemotePortBusy) {
        Write-Warn "Remote port $($bootstrapResult.RemotePortBusy) already appears to be in use on the server. Tunnel startup may fail until you choose a free port."
    }

    Write-Step "Installing server back-key on Windows"
    $authorizedKeysPath = $authorizedKeysTarget.Path
    $authorizedKeysParent = Split-Path -Parent $authorizedKeysPath
    Ensure-Directory -Path $authorizedKeysParent
    if (-not (Test-Path -LiteralPath $authorizedKeysPath)) {
        New-Item -ItemType File -Path $authorizedKeysPath -Force | Out-Null
    }
    Add-LineIfMissing -Path $authorizedKeysPath -Line $bootstrapResult.ServerBackPublicKey

    if ($authorizedKeysTarget.Type -eq "administrators") {
        Repair-AdministratorsAuthorizedKeysAcl -FilePath $authorizedKeysPath
    }
    else {
        Repair-UserAuthorizedKeysAcl -DirectoryPath $authorizedKeysParent -FilePath $authorizedKeysPath
    }

    Restart-Service sshd
    Write-Ok "Windows authorized_keys updated: $authorizedKeysPath"
}
else {
    Write-Warn "Skipping server bootstrap. The script will only configure Windows-side pieces."
}

Write-Step "Writing local SSH config"
$tunnelKeyFileName = [IO.Path]::GetFileName($TunnelKeyPath)
$configBlock = @"
Host $TunnelAlias
  HostName $ServerHost
  User $ServerUser
  IdentityFile ~/.ssh/$tunnelKeyFileName
  IdentitiesOnly yes
  StrictHostKeyChecking accept-new
  ExitOnForwardFailure yes
  ServerAliveInterval 30
  ServerAliveCountMax 3
  RemoteForward $RemoteBindAddress`:$RemotePort 127.0.0.1`:$LocalPort
"@
Set-ManagedBlock -Path $sshConfigPath -Name $TunnelAlias -Content $configBlock
Write-Ok "Local SSH alias ready: $TunnelAlias"

if (-not $SkipAutoStart) {
    Write-Step "Configuring auto-start"
    $vbsContent = @"
Set WshShell = CreateObject("WScript.Shell")
WshShell.Run """C:\Windows\System32\OpenSSH\ssh.exe"" -NT $TunnelAlias", 0, False
"@
    Set-Content -LiteralPath $startupScriptPath -Value $vbsContent -Encoding Ascii
    Write-Ok "Auto-start shortcut created: $startupScriptPath"
}
else {
    Write-Warn "Auto-start creation skipped."
}

Write-Step "Starting reverse tunnel"
$existingProcesses = @(Get-SshProcessForAlias -Alias $TunnelAlias)
if ($ForceRestartTunnel -and $existingProcesses.Count -gt 0) {
    $existingProcesses | ForEach-Object { Stop-Process -Id $_.ProcessId -Force }
    Start-Sleep -Seconds 1
    $existingProcesses = @()
}

if ($existingProcesses.Count -eq 0) {
    $startedProcess = Start-Process `
        -FilePath "C:\Windows\System32\OpenSSH\ssh.exe" `
        -ArgumentList @("-NT", $TunnelAlias) `
        -WindowStyle Hidden `
        -PassThru
    Start-Sleep -Seconds 3

    if ($startedProcess.HasExited) {
        throw "Tunnel process exited immediately. Run 'ssh -vv -NT $TunnelAlias' manually to inspect the exact error."
    }
}
else {
    Write-Warn "Tunnel process is already running for alias $TunnelAlias."
}

if (-not $SkipServerBootstrap) {
    Write-Step "Verifying remote bind and return access"
    $listenCheck = Invoke-Ssh -Arguments @(
        "$ServerUser@$ServerHost",
        "ss -ltn | grep -F '${RemoteBindAddress}:${RemotePort}'"
    ) -IdentityFile $BootstrapIdentityFile -AllowFailure

    if ($listenCheck.ExitCode -ne 0) {
        throw "The server does not show a listener on ${RemoteBindAddress}:${RemotePort}."
    }

    $returnCheck = Invoke-Ssh -Arguments @(
        "$ServerUser@$ServerHost",
        "ssh -o BatchMode=yes -o ConnectTimeout=8 -o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null -i ~/.ssh/$ServerBackKeyName -p $RemotePort ${env:USERNAME}@127.0.0.1 `"hostname && whoami`""
    ) -IdentityFile $BootstrapIdentityFile -AllowFailure

    if ($returnCheck.ExitCode -ne 0) {
        $details = ($returnCheck.Output | Out-String).Trim()
        throw "The reverse tunnel is up, but the server could not log back into Windows through it.`n$details"
    }

    Write-Ok "Return login from server to Windows works."
}

Write-Host ""
Write-Host "Completed." -ForegroundColor Green
Write-Host "Tunnel alias: $TunnelAlias"
Write-Host "Start manually: ssh -NT $TunnelAlias"
Write-Host "Server entry point: ${RemoteBindAddress}:${RemotePort}"
if ($bootstrapResult) {
    Write-Host "From the server: ssh -p $RemotePort ${env:USERNAME}@127.0.0.1"
    Write-Host "Server-side alias: $($bootstrapResult.ServerBackAlias)"
}

if ($script:TranscriptStarted) {
    try {
        Stop-Transcript | Out-Null
    }
    catch {
    }
    $script:TranscriptStarted = $false
}
