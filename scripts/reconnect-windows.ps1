# Run in an elevated Windows PowerShell after stopping the existing Agent.
param(
    [string]$InstallPath = (Join-Path $env:ProgramFiles 'Windows MCP'),
    [string]$DeviceId
)

$ErrorActionPreference = 'Stop'
$identity = [Security.Principal.WindowsIdentity]::GetCurrent()
$principal = [Security.Principal.WindowsPrincipal]::new($identity)
if (!$principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
    throw 'Run this script in Windows PowerShell as administrator.'
}

$agentRoot = (Resolve-Path -LiteralPath $InstallPath).ProviderPath
$agentScripts = Join-Path $agentRoot 'scripts'
. (Join-Path $agentScripts 'Settings.ps1') -LibraryOnly
if ((AutoStart-State) -ne 'OFF' -or @(Find-AgentProcess 'Run.ps1').Count -gt 0 -or
    @(Find-AgentProcess 'GuiAgent.ps1').Count -gt 0) {
    throw 'Select OFF in Settings.bat and close any manual Start.bat session, then retry.'
}

$newOrigin = 'https://mcp.12190529.xyz/home-mcp'
$previousOrigin = $null
if (Test-Path -LiteralPath $script:ConfigPath) {
    $current = Load-Config
    $previousOrigin = [string]$current.origin
    if (!$DeviceId) { $DeviceId = [string]$current.device }
    if ($DeviceId -cne [string]$current.device) {
        throw 'The requested device ID differs from the installed Agent.'
    }
}
if (!$DeviceId) { $DeviceId = (Read-Host 'Device ID').Trim() }
if ($DeviceId -cnotmatch '^[a-z][a-z0-9-]{1,31}$') {
    throw 'Use the exact device ID enrolled on dev.'
}

function Save-ReconnectConfiguration($config) {
    $temporary = $script:ConfigPath + '.' + [Guid]::NewGuid().ToString('N') + '.tmp'
    try {
        Write-Utf8 $temporary (ConvertTo-AgentJson $config)
        if ([IO.File]::Exists($script:ConfigPath)) {
            # Windows PowerShell 5.1 coerces plain $null to an empty string here.
            [IO.File]::Replace($temporary, $script:ConfigPath, [NullString]::Value)
        } else {
            [IO.File]::Move($temporary, $script:ConfigPath)
        }
    } finally {
        [IO.File]::Delete($temporary)
    }
}

$secret = Read-Host "New device token for $DeviceId" -AsSecureString
$pointer = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($secret)
try {
    $token = [Runtime.InteropServices.Marshal]::PtrToStringBSTR($pointer).Trim()
    if ($token -cnotmatch '^[A-Za-z0-9_-]{43}$') { throw 'Invalid device token.' }

    Ensure-Dirs
    Secure-DataDir
    if ($previousOrigin -and $previousOrigin -cne $newOrigin) {
        $archive = Join-Path $script:DataDir ('retired-queues-' + [Guid]::NewGuid().ToString('N'))
        foreach ($name in @('requests', 'outbox')) {
            $queue = Join-Path $script:DataDir $name
            if (@(Get-ChildItem -LiteralPath $queue -Force).Count -eq 0) { continue }
            if (!(Test-Path -LiteralPath $archive)) {
                New-Item -ItemType Directory -Path $archive | Out-Null
            }
            Move-Item -LiteralPath $queue -Destination (Join-Path $archive $name)
        }
        Ensure-Dirs
    }
    $guiTokenPath = Join-Path $script:DataDir 'gui-token.txt'
    if (!(Test-Path -LiteralPath $guiTokenPath)) {
        Write-Utf8 $guiTokenPath (New-Token 32)
    }
    Save-ReconnectConfiguration @{
        version = 2
        origin = $newOrigin
        device = $DeviceId
        token = $token
    }
} finally {
    [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($pointer)
    $secret.Dispose()
    $token = $null
}

Write-Host "Configuration saved for $DeviceId. Select ON in Settings.bat to start the Agent."
