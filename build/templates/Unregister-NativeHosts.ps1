# Unregisters the FanVPN Private native messaging hosts (HKCU, per user).

$ErrorActionPreference = "Stop"

$targets = [ordered]@{
    "com.fanvpnprivate.chrome" = "HKCU:\Software\Google\Chrome\NativeMessagingHosts"
    "com.fanvpnprivate.edge"   = "HKCU:\Software\Microsoft\Edge\NativeMessagingHosts"
}

foreach ($name in $targets.Keys) {
    $key = Join-Path $targets[$name] $name
    if (Test-Path -LiteralPath $key) {
        Remove-Item -LiteralPath $key -Recurse -Force
        Write-Output "unregistered $name"
    } else {
        Write-Output "not registered: $name"
    }
}

Write-Output ""
Write-Output "Remaining manual steps if you fully uninstall:"
Write-Output "  1. remove the unpacked extensions in the browser"
Write-Output "  2. delete this portable folder"
Write-Output "  3. delete %LOCALAPPDATA%\FanVPNPrivate (database, logs, token)"
