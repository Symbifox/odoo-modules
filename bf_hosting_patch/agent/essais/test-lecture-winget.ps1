# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).
<#
Essais de la lecture de winget par symbifox-hostd.ps1.

    powershell -NoProfile -ExecutionPolicy Bypass -File .\test-lecture-winget.ps1

Les deux fichiers .txt sont des sorties BRUTES de `winget upgrade --source
winget`, capturées octet pour octet sur la machine d'essai : une session
d'administrateur (6 applications) et SYSTEM (aucune, après 46 barres de
progression du téléchargement de l'index). Rendre le code de sortie = nombre
d'échecs.

Ce qui est éprouvé, c'est ce qui a déjà menti une fois à l'essai :
  - un découpage au seul `\n` vidait toutes les lignes (CRLF), et le tableau
    vide se lisait « 0 application » ;
  - un filtre de « dessin » trop large jetait la ligne de tirets du tableau ;
  - une sortie qu'on ne sait pas lire doit rendre INCONNU, jamais zéro.
#>
$ErrorActionPreference = "Stop"
$here = Split-Path -Parent $MyInvocation.MyCommand.Path
$agent = Join-Path (Split-Path -Parent $here) "symbifox-hostd.ps1"

# Les fonctions de l'agent, sans l'exécuter (il prend une commande et sort).
$ast = [System.Management.Automation.Language.Parser]::ParseFile($agent, [ref]$null, [ref]$null)
foreach ($f in $ast.FindAll({ $args[0] -is [System.Management.Automation.Language.FunctionDefinitionAst] }, $true)) {
    if ($f.Name -in @("Remove-WingetNoise", "ConvertFrom-WingetTable")) {
        Invoke-Expression $f.Extent.Text
    }
}

$script:failures = 0
function Check([string]$Name, [bool]$Ok, [string]$Detail = "") {
    if ($Ok) { [Console]::Out.WriteLine("ok      $Name") }
    else { $script:failures++; [Console]::Out.WriteLine("ÉCHEC   $Name $Detail") }
}
function Read-Raw([string]$File) {
    return [IO.File]::ReadAllText((Join-Path $here $File), (New-Object Text.UTF8Encoding $false))
}

# 1. Le tableau réel d'une session d'administrateur.
$six = ConvertFrom-WingetTable (Read-Raw "winget-6-applications.txt")
Check "six applications lues" ($null -ne $six -and $six.Count -eq 6) "($(if ($null -eq $six) {'NULL'} else {$six.Count}))"
$vc = @($six | Where-Object { $_.name -eq "Microsoft.VCLibs.Desktop.14" })
Check "identifiant lu derrière un nom de 53 caractères" ($vc.Count -eq 1)
Check "versions lues à leur colonne" ($vc.Count -eq 1 -and $vc[0].version_installed -eq "14.0.30704.0" -and $vc[0].version_candidate -eq "14.0.33728.0")
Check "winget ne dit jamais « sécurité »" (@($six | Where-Object { $_.is_security }).Count -eq 0)

# 2. Rien à mettre à jour, sous SYSTEM, après le téléchargement de l'index.
$none = ConvertFrom-WingetTable (Read-Raw "winget-aucune.txt")
Check "aucune application = zéro, pas inconnu" ($null -ne $none -and $none.Count -eq 0)

# 3. Une sortie sans tableau qu'on ne sait pas lire = INCONNU.
$garbage = "Une erreur`r`nqui tient`r`nsur plusieurs`r`nlignes`r`net aucun tableau`r`n"
Check "sortie illisible = inconnu" ($null -eq (ConvertFrom-WingetTable $garbage))

# 4. Le tableau avec la colonne Source (sans --source, ou une autre version).
# Colonnes alignées comme winget les aligne : sur la largeur de l'intitulé.
$five = "Name            Id              Version Available Source`r`n" +
        "--------------------------------------------------------`r`n" +
        "Mozilla Firefox Mozilla.Firefox 145.0   146.0.1   winget`r`n" +
        "1 upgrades available.`r`n"
$ff = ConvertFrom-WingetTable $five
Check "colonne Source lue dans l'origine" ($null -ne $ff -and $ff.Count -eq 1 -and $ff[0].origin -eq "winget (winget)" -and $ff[0].version_candidate -eq "146.0.1")

# 5. Le nettoyage de la sortie rapportée à Odoo garde le tableau.
$clean = Remove-WingetNoise (Read-Raw "winget-6-applications.txt")
Check "nettoyage : la ligne de tirets reste" ($clean -match "(?m)^-{10,}")
Check "nettoyage : les applications restent" ($clean -match "Microsoft\.Teams")
Check "nettoyage : plus aucune roue" ($clean -notmatch "(?m)^\s*[-\\|/]\s*$")
$cleanNone = Remove-WingetNoise (Read-Raw "winget-aucune.txt")
Check "nettoyage : plus aucune barre" ($cleanNone -notmatch "[█▒]")
Check "nettoyage : le message utile reste" ($cleanNone -match "No installed package found")

[Console]::Out.WriteLine("")
[Console]::Out.WriteLine("$script:failures échec(s)")
exit $script:failures
