param(
    [string]$Device,
    [switch]$ConnectOnly,
    [switch]$Demo
)
$ErrorActionPreference = 'Stop'
. "$PSScriptRoot\harmony-tools.ps1"
$hdc = "$(Get-DevEcoHome)\sdk\default\openharmony\toolchains\hdc.exe"
$targets = @(& $hdc list targets | ForEach-Object { $_.Trim() } | Where-Object { $_ -match '^127\.0\.0\.1:\d+$' })
if (!$Device -and $targets.Count -eq 1) { $Device = $targets[0] }
if (!$Device -or $Device -notin $targets) {
    throw "Start a local emulator in DevEco Device Manager. For multiple emulators specify -Device 127.0.0.1:port. Found: $targets"
}
function Invoke-EmulatorCommand([string[]]$CommandArgs, [string]$Success) {
    $result = (& $hdc -t $Device @CommandArgs | Out-String).Trim()
    if ($LASTEXITCODE -ne 0 -or $result -notmatch $Success) {
        throw "hdc $CommandArgs failed: $result"
    }
    Write-Host $result
}
if ($Demo) {
    if ($ConnectOnly) { throw '-Demo does not use an API connection.' }
    $file = 'ohcg-native-demo-harmonyos-unsigned.hap'
    $bundle = 'com.ohcg.telemetrydemo'
} else {
    $file = 'ohcg-harmonyos-emulator-unsigned.hap'
    $bundle = 'com.ohcg.workbench'
    try {
        $health = Invoke-RestMethod -Uri 'http://127.0.0.1:8080/api/integration/health' -TimeoutSec 5
        if (!$health.ok -or !$health.generator.pipeline) { throw 'OHCG service unavailable.' }
        $ports = (& $hdc -t $Device fport ls | Out-String)
        $pattern = '(?m)^' + [regex]::Escape($Device) + '\s+tcp:8080\s+tcp:8080\s+\[Reverse\]'
        if ($ports -notmatch $pattern) {
            Invoke-EmulatorCommand @('rport','tcp:8080','tcp:8080') 'success|forwardport result:ok'
        }
        Write-Host "OHCG API available via $Device."
    } catch {
        if ($ConnectOnly) { throw }
        Write-Warning "Offline editor available. For generation and tuning run start.cmd, then start-harmony-app.cmd -ConnectOnly. $_"
    }
    if ($ConnectOnly) { return }
}
$hap = Join-Path "$PSScriptRoot\artifacts" $file
if (!(Test-Path -LiteralPath $hap)) { throw "Build the HAP first. Missing $hap" }
Invoke-EmulatorCommand @('install','-r',$hap) 'install bundle successfully'
Invoke-EmulatorCommand @('shell','aa','start','-a','EntryAbility','-b',$bundle) 'start ability successfully'
