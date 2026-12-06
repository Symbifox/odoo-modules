# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).
<#
Essais des refus de symbifox-hostd.ps1 devant un ordre qu'il ne doit pas
exécuter, quoi qu'en dise le serveur.

    powershell -NoProfile -ExecutionPolicy Bypass -File .\test-ordres-refuses.ps1

Rien ne sort de la machine et rien ne s'installe : l'envoi au serveur est
intercepté, et winget ou Windows Update appelés feraient échouer l'essai.
Rendre le code de sortie = nombre d'échecs.

Ce qui est éprouvé :
  - un nom de paquet qui porterait une OPTION de winget (« a" "--override" … »)
    est refusé en 76 avant tout appel ;
  - un argument de winget qui porte un guillemet n'est jamais passé ;
  - un ordre sans destinataire, ou destiné à une autre machine, est refusé en 78.
#>
$ErrorActionPreference = "Stop"
$here = Split-Path -Parent $MyInvocation.MyCommand.Path
$agent = Join-Path (Split-Path -Parent $here) "symbifox-hostd.ps1"

$ast = [System.Management.Automation.Language.Parser]::ParseFile($agent, [ref]$null, [ref]$null)
# La VRAIE règle de nom de l'agent, pas une copie.
$rule = $ast.FindAll({ $args[0] -is [System.Management.Automation.Language.AssignmentStatementAst] -and
    $args[0].Left.Extent.Text -eq '$PACKAGE_NAME' }, $false) | Select-Object -First 1
Invoke-Expression $rule.Extent.Text
foreach ($f in $ast.FindAll({ $args[0] -is [System.Management.Automation.Language.FunctionDefinitionAst] }, $true)) {
    if ($f.Name -in @("Invoke-Order", "Invoke-Winget", "Test-OrderTooOld", "Utc")) {
        Invoke-Expression $f.Extent.Text
    }
}

# Ce qui sortirait de la machine, intercepté.
$ROOT = "C:\ProgramData\Symbifox"; $APPLY_FLAG = "$ROOT\apply-allowed"; $MAX_ORDER_AGE_HOURS = 24
$script:sent = @(); $script:launched = @()
function Test-ApplyAllowed { return $true }
function Get-MachineId { return "machine-essai" }
function Write-Err([string]$Message) { }
function Say([string]$Message) { }
function Send-Json($BaseUrl, $Path, $Body, $Token, $Method = "POST") { $script:sent += , $Body; return @{ ok = $true } }
function Find-Winget { $script:launched += "winget"; return $null }
function Search-WindowsUpdate { $script:launched += "wu"; return @() }
function Get-Pending { $script:launched += "pending"; return @{} }

$script:failures = 0
function Check([string]$Name, [bool]$Ok, [string]$Detail = "") {
    if ($Ok) { [Console]::Out.WriteLine("ok      $Name") }
    else { $script:failures++; [Console]::Out.WriteLine("ÉCHEC   $Name $Detail") }
}
function New-Job([string]$Target, [string[]]$Packages) {
    return [pscustomobject]@{ id = 1; scope = "named"; machine_id = $Target; packages = $Packages
        created = (Get-Date).ToUniversalTime().ToString("yyyy-MM-dd HH:mm:ss"); max_age_hours = 24
        reboot_after = "never" }
}
function Run($Job) {
    $script:sent = @(); $script:launched = @()
    $code = Invoke-Order @{ url = "https://odoo.example.com"; token = "t" } $Job
    $last = if ($script:sent.Count) { $script:sent[-1] } else { @{} }
    return @($code, $last.exit_code, $script:launched.Count)
}

# 1. La règle elle-même.
foreach ($n in @("7zip.7zip", "KB890830", "Mozilla.Firefox", "Git.Git")) {
    Check "nom accepté : $n" ($n -cmatch $PACKAGE_NAME)
}
foreach ($n in @('a" "--override" "/LOADINF=\\x\y', "--override", "-h", "a b", "a=1", "x`n", "openssh-server-", "KB١٢٣٤")) {
    Check "nom refusé : $($n -replace "`n", '\n')" (-not ($n -cmatch $PACKAGE_NAME))
}

# 2. L'ordre : refusé en 76, avant tout appel.
$r = Run (New-Job "machine-essai" @("7zip.7zip", 'a" "--override" "/LOADINF=\\x\y'))
Check "option déguisée en nom : refus 76" ($r[0] -eq 1 -and $r[1] -eq 76) "code=$($r[0]) rapport=$($r[1])"
Check "option déguisée en nom : rien lancé" ($r[2] -eq 0) "lancés=$($r[2])"

# 3. Le destinataire.
$r = Run (New-Job "" @("7zip.7zip"))
Check "ordre sans destinataire : refus 78" ($r[0] -eq 1 -and $r[1] -eq 78) "code=$($r[0]) rapport=$($r[1])"
$r = Run (New-Job "autre-machine" @("7zip.7zip"))
Check "ordre pour une autre machine : refus 78" ($r[0] -eq 1 -and $r[1] -eq 78) "code=$($r[0]) rapport=$($r[1])"

# 4. winget ne reçoit jamais un guillemet.
$script:launched = @()
$w = Invoke-Winget @("upgrade", "--id", 'a" "--override', "--exact")
Check "guillemet : winget pas lancé" ($w[0] -eq -1 -and $script:launched.Count -eq 0) "code=$($w[0])"

[Console]::Out.WriteLine("$script:failures échec(s)")
exit $script:failures
