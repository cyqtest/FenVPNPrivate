# Registers the FanVPN Private native messaging hosts for the current user.
# Per-user (HKCU) registration: no administrator rights required.
# Run from anywhere:  powershell -ExecutionPolicy Bypass -File .\Register-NativeHosts.ps1

$ErrorActionPreference = "Stop"

$hostsDir = Join-Path $PSScriptRoot "hosts"
$targets = [ordered]@{
    "com.fanvpnprivate.chrome" = "HKCU:\Software\Google\Chrome\NativeMessagingHosts"
    "com.fanvpnprivate.edge"   = "HKCU:\Software\Microsoft\Edge\NativeMessagingHosts"
}

foreach ($name in $targets.Keys) {
    $manifestPath = Join-Path $hostsDir "$name.json"
    if (-not (Test-Path -LiteralPath $manifestPath)) {
        throw "manifest not found: $manifestPath"
    }
    $key = Join-Path $targets[$name] $name
    New-Item -Path $key -Force | Out-Null
    Set-ItemProperty -Path $key -Name "(default)" -Value $manifestPath
    Write-Output "registered $name"
    Write-Output "  manifest: $manifestPath"
}

Write-Output ""
Write-Output "Done. Next: load the unpacked extensions from the extension\ folder"
Write-Output "(chrome://extensions / edge://extensions, developer mode)."
Write-Output "The extension ID shown by the browser must match the ID baked into the manifests."
