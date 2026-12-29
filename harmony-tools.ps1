function Get-DevEcoHome {
    $locations = @($env:DEVECO_HOME)
    if ($env:DEVECO_SDK_HOME) { $locations += Split-Path $env:DEVECO_SDK_HOME }
    $bin = [Environment]::GetEnvironmentVariable('DevEco Studio')
    if ($bin) { $locations += Split-Path $bin.TrimEnd(';','\') }
    $locations += @("D:\DevEco\Studio", "$env:ProgramFiles\Huawei\DevEco Studio", "$env:LOCALAPPDATA\Huawei\DevEco Studio")
    foreach ($dir in $locations) {
        if ($dir -and (Test-Path -LiteralPath "$dir\tools\hvigor\bin\hvigorw.bat")) { return $dir }
    }
    throw 'Set DEVECO_HOME to the DevEco Studio installation directory.'
}
