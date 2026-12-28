# Started by allow_firewall.bat.
$ErrorActionPreference = "Stop"
$name = "Maya AI server"
try {
    Get-NetFirewallRule -DisplayName $name -ErrorAction SilentlyContinue | Remove-NetFirewallRule
    New-NetFirewallRule -DisplayName $name -Direction Inbound -Action Allow -Protocol TCP `
        -LocalPort 8100 -RemoteAddress LocalSubnet -Profile Any | Out-Null
    Write-Host "Port 8100 is open for your own network."

    $python = Join-Path $PSScriptRoot "venv\Scripts\python.exe"
    if (Test-Path $python) {
        # The real Python behind the venv, and the venv's own file.
        $programs = @($python, (& $python -c "import sys; print(sys._base_executable)"))
        foreach ($program in $programs) {
            Get-NetFirewallApplicationFilter -Program $program -ErrorAction SilentlyContinue |
                Get-NetFirewallRule |
                Where-Object { $_.Direction -eq "Inbound" -and $_.Action -eq "Block" } |
                ForEach-Object {
                    Write-Host "Removed the rule that blocked: $program"
                    $_ | Remove-NetFirewallRule
                }
        }
    }
    Write-Host "Done. Start Maya again."
} catch {
    Write-Host "This did not work: $_"
}
