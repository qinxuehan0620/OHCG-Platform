# OHCG environment checker (ASCII messages for Windows PowerShell 5 compatibility)
$ErrorActionPreference = "SilentlyContinue"
$root = Split-Path -Parent $MyInvocation.MyCommand.Path
function Report($name, $ok, $detail, $hint) {
    if ($ok) { Write-Host ("[OK]      {0}: {1}" -f $name, $detail) -ForegroundColor Green }
    else { Write-Host ("[MISSING] {0}: {1}" -f $name, $detail) -ForegroundColor Yellow; if ($hint) { Write-Host ("          -> {0}" -f $hint) } }
}

Write-Host "=== OHCG integrated platform / HarmonyOS environment check ===" -ForegroundColor Cyan
$node = Get-Command node -ErrorAction SilentlyContinue
if ($node) { $nodeVer = (& node --version) -join " "; Report "Node.js" ($LASTEXITCODE -eq 0) "$nodeVer ($($node.Source))" "Install Node.js 18+ from https://nodejs.org/" }
else { Report "Node.js" $false "not found" "Install Node.js 18+ from https://nodejs.org/" }

$python = $null
$pyCandidates = @()
if ($env:OHCG_PYTHON) { $pyCandidates += $env:OHCG_PYTHON }
$pyCandidates += (Join-Path $root "tuning\.venv\Scripts\python.exe")
foreach ($candidate in $pyCandidates) {
    if ($candidate -and (Test-Path -LiteralPath $candidate)) { $python = $candidate; break }
}
if (-not $python) {
    foreach ($pair in @(@("py","-3.13"), @("py","-3.12"), @("py","-3.11"), @("py","-3.10"))) {
        $out = (& $pair[0] $pair[1] -c "import sys; print(sys.version.split()[0])") 2>$null
        if ($LASTEXITCODE -eq 0 -and $out) { $python = "$($pair[0]) $($pair[1])"; break }
    }
}
if ($python) { Report "Python 3.10+" $true $python "Set OHCG_PYTHON if Node cannot detect it." }
else { Report "Python 3.10+" $false "not found" "Install Python 3.10+ or set OHCG_PYTHON to python.exe" }

$editorBuilt = Test-Path -LiteralPath (Join-Path $root "editor\dist\index.html")
Report "Vue editor build" $editorBuilt $(if ($editorBuilt) { "editor\dist\index.html" } else { "not built" }) "Run: cd editor; npm.cmd install; npm.cmd run build (or start.cmd rebuilds it)"
$server = Test-Path -LiteralPath (Join-Path $root "server.js")
Report "Integrated server" $server "server.js" "Run start.cmd in the repository root"

Write-Host ""
Write-Host "=== HarmonyOS PC toolchain ===" -ForegroundColor Cyan
$studioCandidates = @(
    (Join-Path $env:ProgramFiles "Huawei\DevEco Studio"),
    (Join-Path ${env:ProgramFiles(x86)} "Huawei\DevEco Studio"),
    "D:\DevEco\Studio",
    "D:\Huawei\DevEco Studio",
    (Join-Path $env:LOCALAPPDATA "Huawei\DevEcoStudio")
)
$studio = $studioCandidates | Where-Object { $_ -and (Test-Path -LiteralPath $_) } | Select-Object -First 1
Report "DevEco Studio" ([bool]$studio) $(if ($studio) { $studio } else { "not found" }) "Install DevEco Studio (Windows 10/11 64-bit); see docs\harmony-pc-guide.md"

$sdkCandidates = @()
if ($env:OHOS_BASE_SDK_HOME) { $sdkCandidates += $env:OHOS_BASE_SDK_HOME }
if ($env:DEVECO_SDK_HOME) { $sdkCandidates += $env:DEVECO_SDK_HOME }
if ($studio) { $sdkCandidates += (Join-Path $studio "sdk") }
$sdkCandidates += @("D:\DevEco\Sdk", "D:\Huawei\Sdk", (Join-Path $env:LOCALAPPDATA "Huawei\Sdk"), (Join-Path $env:ProgramFiles "Huawei\DevEco Studio\sdk"))
$sdk = $sdkCandidates | Where-Object { $_ -and (Test-Path -LiteralPath $_) } | Select-Object -First 1
Report "HarmonyOS/OpenHarmony SDK" ([bool]$sdk) $(if ($sdk) { $sdk } else { "not found" }) "Install SDK via DevEco (embedded HarmonyOS SDK path: DevEco Studio\sdk)"

$hdc = Get-Command hdc -ErrorAction SilentlyContinue
if (-not $hdc -and $sdk) { $hdc = Get-ChildItem -Path $sdk -Filter "hdc.exe" -Recurse -ErrorAction SilentlyContinue | Select-Object -First 1 }
$hdcPath = if ($hdc) { if ($hdc.Source) { $hdc.Source } else { $hdc.FullName } } else { $null }
Report "hdc" ([bool]$hdcPath) $(if ($hdcPath) { $hdcPath } else { "not found" }) "Installed with SDK; add to PATH or use the copy under the SDK toolchains folder"

$hap = Join-Path $root "artifacts\ohcg-demo-unsigned.hap"
Report "Prebuilt HAP" (Test-Path -LiteralPath $hap) $hap "Expected in artifacts folder (unsigned; sign in DevEco before device install)"
$harmonyHap = Join-Path $root "artifacts\ohcg-harmonyos-emulator-unsigned.hap"
Report "HarmonyOS emulator HAP (verified)" (Test-Path -LiteralPath $harmonyHap) $harmonyHap "Built and installed in Local Emulator on 2026-12-24"
$ohProjects = Get-ChildItem -LiteralPath (Join-Path $root "openharmony-demo") -Filter "build-profile.json5" -ErrorAction SilentlyContinue
Report "OpenHarmony demo source" ([bool]$ohProjects) (Join-Path $root "openharmony-demo") "Open this folder in DevEco Studio"
$emuRoot = Join-Path $env:LOCALAPPDATA "Huawei\Emulator\deployed"
$emuInfo = Join-Path $emuRoot "lists.json"
Report "Local emulator instance" (Test-Path -LiteralPath $emuInfo) $(if (Test-Path -LiteralPath $emuInfo) { "Huawei_Phone ($emuRoot)" } else { "not created" }) "Create via DevEco Device Manager: New Emulator -> Huawei_Phone"
$imgRoot = Join-Path $env:LOCALAPPDATA "Huawei\Sdk\system-image"
Report "Emulator system image" (Test-Path -LiteralPath $imgRoot) $(if (Test-Path -LiteralPath $imgRoot) { $imgRoot } else { "not downloaded" }) "Download via Device Manager -> New Emulator -> phone image"

$cs = Get-CimInstance Win32_ComputerSystem -ErrorAction SilentlyContinue
$hv = if ($cs) { [bool]$cs.HypervisorPresent } else { $false }
Write-Host ("[INFO]    Hypervisor present: {0}" -f $hv)
Write-Host "          Emulator needs CPU virtualization (Intel VT-x / AMD-V) enabled; Previewer does not need an emulator."
Write-Host ""
Write-Host "Next steps:" -ForegroundColor Cyan
Write-Host "1. Run start.cmd to use the browser platform: http://127.0.0.1:8080/"
Write-Host "2. For the HarmonyOS app on this PC: open Device Manager -> Huawei_Phone -> start; then use hdc install on artifacts\ohcg-harmonyos-emulator-unsigned.hap (verified on 2026-12-24)."
Write-Host "3. See README.md for build instructions."
