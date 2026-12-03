# Registers the FanVPN Private native messaging hosts for development.
#
# Usage (from the repo root):
#   powershell -ExecutionPolicy Bypass -File build\register_native_hosts_dev.ps1 `
#     -Browser chrome -ExtensionId <UNPACKED_EXTENSION_ID> `
#     -HostName com.fanvpnprivate.chrome -HostCmd installer\native-host\native-host-chrome.cmd
#
# The extension ID of an unpacked extension is stable per load path; copy it
# from chrome://extensions after "Load unpacked". allowed_origins must contain
# the exact ID (Chrome does not accept wildcards).
param(
    [Parameter(Mandatory = $true)][ValidateSet("chrome", "edge")] [string]$Browser,
    [Parameter(Mandatory = $true)][string]$ExtensionId,
    [Parameter(Mandatory = $true)][string]$HostName,
    [Parameter(Mandatory = $true)][string]$HostCmd
)

$ErrorActionPreference = "Stop"

$repoRoot = Split-Path -Parent $PSScriptRoot
$hostDir = Join-Path $repoRoot "installer\native-host"
$hostCmdPath = (Resolve-Path (Join-Path $repoRoot $HostCmd)).Path

# 1. generate the per-machine manifest next to the wrapper
$manifest = @{
    name           = $HostName
    description    = "FanVPN Private native messaging host ($Browser)"
    path           = $hostCmdPath
    type           = "stdio"
    allowed_origins = @("chrome-extension://$ExtensionId/")
}
$manifestPath = Join-Path $hostDir "$HostName.json"
$manifest | ConvertTo-Json | Set-Content -LiteralPath $manifestPath -Encoding utf8

# 2. write the HKCU registration key (per-user, no admin required)
$regPaths = @{
    chrome = "HKCU:\Software\Google\Chrome\NativeMessagingHosts"
    edge   = "HKCU:\Software\Microsoft\Edge\NativeMessagingHosts"
}
$key = Join-Path $regPaths[$Browser] $HostName
New-Item -Path $key -Force | Out-Null
Set-ItemProperty -Path $key -Name "(default)" -Value $manifestPath

Write-Output "registered $HostName"
Write-Output "  manifest: $manifestPath"
Write-Output "  registry: $key"
