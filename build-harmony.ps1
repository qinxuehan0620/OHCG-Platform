param(
    [ValidateSet('Workbench', 'Demo', 'OpenHarmony')]
    [string]$Target = 'Workbench',
    [string]$BuildRoot = $env:TEMP,
    [string]$OpenHarmonySdk = $env:OHOS_BASE_SDK_HOME
)
$ErrorActionPreference = 'Stop'
. "$PSScriptRoot\harmony-tools.ps1"
$studio = Get-DevEcoHome
$env:DEVECO_SDK_HOME = "$studio\sdk"
$env:JAVA_HOME = "$studio\jbr"
$env:Path = "$studio\tools\node;$env:Path"
$workbench = "$PSScriptRoot\harmonyos-emulator-app"
$source = "$PSScriptRoot\openharmony-demo"
$output = 'ohcg-native-demo-harmonyos-unsigned.hap'
if ($Target -eq 'Workbench') {
    $source = $workbench
    $output = 'ohcg-harmonyos-emulator-unsigned.hap'
    & node "$PSScriptRoot\editor\build-harmony.mjs"
    if ($LASTEXITCODE) { throw 'Editor build failed. Check editor dependencies (npm ci --prefix editor).' }
} elseif ($Target -eq 'OpenHarmony') {
    if (!$OpenHarmonySdk -or !(Test-Path -LiteralPath "$OpenHarmonySdk\12\ets")) {
        throw 'Set OHOS_BASE_SDK_HOME or -OpenHarmonySdk to the OpenHarmony SDK directory containing 12\ets. Use -Target Demo for the HarmonyOS emulator.'
    }
    $env:OHOS_BASE_SDK_HOME = (Resolve-Path -LiteralPath $OpenHarmonySdk).Path
    $output = 'ohcg-native-demo-openharmony-unsigned.hap'
}

# Hvigor rejects non-ASCII project paths. Only copy the source modules, never old caches.
$base = [IO.Path]::GetFullPath($BuildRoot)
if ($base -match '[^\x20-\x7E]') { throw 'Use -BuildRoot with an ASCII directory, for example D:\OHCG-Build.' }
$stage = Join-Path $base ("ohcg-" + [guid]::NewGuid().ToString('N').Substring(0,10))
New-Item -ItemType Directory -Path $stage | Out-Null
New-Item -ItemType Directory -Path "$stage\entry" | Out-Null
try {
    foreach ($part in 'AppScope','hvigor','hvigorfile.ts','oh-package.json5','build-profile.json5','entry\src','entry\hvigorfile.ts','entry\oh-package.json5','entry\build-profile.json5') {
        Copy-Item -LiteralPath "$source\$part" -Destination "$stage\$part" -Recurse
    }
    if ($Target -eq 'Demo') {
        # Adapt only the staged copy. The original stays an OpenHarmony API 12 project.
        Copy-Item -LiteralPath "$workbench\build-profile.json5" -Destination "$stage\build-profile.json5" -Force
        $encoding = New-Object System.Text.UTF8Encoding($false)
        $modulePath = "$stage\entry\src\main\module.json5"
        $module = Get-Content -Raw -Encoding UTF8 -LiteralPath $modulePath | ConvertFrom-Json
        $module.module.deviceTypes = @('phone','tablet')
        [IO.File]::WriteAllText($modulePath, ($module | ConvertTo-Json -Depth 20), $encoding)
    }
    Push-Location -LiteralPath $stage
    try {
        & "$studio\tools\hvigor\bin\hvigorw.bat" assembleHap --no-daemon
        if ($LASTEXITCODE) { throw "Hvigor failed ($LASTEXITCODE)." }
    } finally { Pop-Location }
    $hap = "$stage\entry\build\default\outputs\default\entry-default-unsigned.hap"
    $dest = Join-Path "$PSScriptRoot\artifacts" $output
    Copy-Item -LiteralPath $hap -Destination $dest -Force
    Write-Host "Built $dest"
} finally {
    $resolved = (Resolve-Path -LiteralPath $stage).Path
    if ($resolved -eq $stage -and (Split-Path $resolved -Leaf) -match '^ohcg-[a-f0-9]{10}$') {
        try { Remove-Item -LiteralPath $resolved -Recurse -Force }
        catch { Write-Warning "Temporary build directory retained: $resolved" }
    }
}
