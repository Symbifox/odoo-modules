# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).
<#
Pose l'agent Windows sur une machine. À lancer UNE fois, dans un PowerShell
ouvert « en tant qu'administrateur » :

    powershell -ExecutionPolicy Bypass -File .\install.ps1 -Url https://bluefoxconsultant.com -Code CODE

Ce que ça pose :
  - C:\ProgramData\Symbifox, VERROUILLÉ : SYSTEM et Administrateurs seulement ;
  - l'agent dans ce dossier, et sa configuration (le jeton de la machine) ;
  - la tâche « \Symbifox\Relevé » : chaque jour et au démarrage, sous SYSTEM ;
  - la tâche « \Symbifox\Interrogation » : aux 5 minutes, ACTIVE SEULEMENT si
    le consentement existe déjà.

⚠️ L'installateur ne pose PAS le consentement : un consentement qu'un script
accorde n'est pas un consentement.
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)][string]$Url,
    [Parameter(Mandatory = $true)][string]$Code,
    [switch]$AllowHttp
)

$ErrorActionPreference = "Stop"
$ROOT = Join-Path $env:ProgramData "Symbifox"
$AGENT = Join-Path $ROOT "symbifox-hostd.ps1"
$FLAG = Join-Path $ROOT "apply-allowed"
$TASKS = "\Symbifox\"

$identity = [Security.Principal.WindowsIdentity]::GetCurrent()
if (-not (New-Object Security.Principal.WindowsPrincipal $identity).IsInRole(
        [Security.Principal.WindowsBuiltInRole]::Administrator)) {
    Write-Error ("À lancer dans un PowerShell « en tant qu'administrateur » : " +
                 "les tâches planifiées sous SYSTEM et le dossier verrouillé l'exigent.")
    exit 2
}

# ----------------------------------------------------------------------
# 1. Le dossier, verrouillé AVANT d'y poser quoi que ce soit.
# 🔴 C:\ProgramData laisse par défaut « Utilisateurs » créer des fichiers dans
# ses sous-dossiers. Hérité tel quel, ce dossier laisserait n'importe quel
# compte (a) REMPLACER l'agent, qui tourne sous SYSTEM : élévation de
# privilèges ; (b) poser apply-allowed : consentement usurpé. L'héritage est
# donc coupé, et seuls SYSTEM et Administrateurs gardent un droit.
# ----------------------------------------------------------------------
$ALLOWED = @("S-1-5-18", "S-1-5-32-544")   # SYSTEM, Administrateurs
function Test-Reparse($Item) { return [bool]($Item.Attributes -band [IO.FileAttributes]::ReparsePoint) }
# Write-Error lèverait (ErrorActionPreference = Stop) avant d'atteindre le exit.
function Stop-Install([string]$Message) { $host.UI.WriteErrorLine($Message); exit 2 }

# 🔴 Un dossier DÉJÀ LÀ peut avoir été créé par un compte ordinaire, qui y
# resterait propriétaire de ses fichiers (et donc maître de leurs droits) :
# il remplacerait plus tard l'agent, qui tourne sous SYSTEM. Ou ce dossier
# peut être une jonction, qui renverrait le verrouillage ailleurs. On refuse
# plutôt que de réparer : le seul état sûr est un dossier qu'on a créé.

# Les droits voulus, construits AVANT que le dossier existe.
$acl = New-Object Security.AccessControl.DirectorySecurity
$acl.SetAccessRuleProtection($true, $false)
$inherit = [Security.AccessControl.InheritanceFlags]"ContainerInherit, ObjectInherit"
foreach ($sid in $ALLOWED) {
    $who = New-Object Security.Principal.SecurityIdentifier $sid
    $acl.AddAccessRule((New-Object Security.AccessControl.FileSystemAccessRule $who,
        "FullControl", $inherit, "None", "Allow"))
}
$admins = New-Object Security.Principal.SecurityIdentifier "S-1-5-32-544"
$acl.SetOwner($admins)

if (Test-Path -LiteralPath $ROOT) {
    $item = Get-Item -LiteralPath $ROOT -Force
    if (Test-Reparse $item) {
        Stop-Install "$ROOT est un lien (jonction), pas un dossier. Le supprimer, puis relancer."
    }
    $owner = (Get-Acl -LiteralPath $ROOT).GetOwner([Security.Principal.SecurityIdentifier]).Value
    if ($ALLOWED -notcontains $owner) {
        Stop-Install ("$ROOT existe déjà et appartient à $owner, ni SYSTEM ni le groupe " +
                      "Administrateurs : un autre compte a pu y poser des fichiers. " +
                      "Supprimer le dossier, puis relancer.")
    }
    # 🔴 Un dossier qui laissait un compte ordinaire écrire ne se RÉPARE pas : on ne
    # sait pas tout ce qui a pu y être posé (un faux powershell.exe, un lien dur, une
    # jonction posée entre deux contrôles). On refuse.
    $write = [Security.AccessControl.FileSystemRights]"Write, Modify, FullControl, CreateFiles, AppendData, TakeOwnership, ChangePermissions"
    foreach ($rule in (Get-Acl -LiteralPath $ROOT).Access) {
        if ($rule.AccessControlType -ne "Allow") { continue }
        if (([int]$rule.FileSystemRights -band [int]$write) -eq 0) { continue }
        $sid = try { $rule.IdentityReference.Translate([Security.Principal.SecurityIdentifier]).Value } catch { "" }
        if ($ALLOWED -notcontains $sid) {
            Stop-Install ("$ROOT laisse un compte ordinaire ($($rule.IdentityReference)) y écrire : " +
                          "rien de ce qu'il contient n'est sûr. Supprimer le dossier, puis relancer.")
        }
    }
    foreach ($c in @(Get-ChildItem -LiteralPath $ROOT -Force -Recurse)) {
        if (Test-Reparse $c) { Stop-Install "$($c.FullName) est un lien. Le supprimer, puis relancer." }
    }
    # Fermé et aux bonnes mains (réinstallation) : on reprend les droits voulus.
    Set-Acl -Path $ROOT -AclObject $acl
    # Les fichiers déjà là reprennent les droits du dossier, et les Administrateurs
    # pour propriétaire : un propriétaire peut réécrire les droits.
    Get-ChildItem -LiteralPath $ROOT -Force -Recurse | ForEach-Object {
        $child = Get-Acl -LiteralPath $_.FullName
        $child.SetOwner($admins)
        $child.SetAccessRuleProtection($false, $false)
        foreach ($rule in @($child.Access | Where-Object { -not $_.IsInherited })) {
            [void]$child.RemoveAccessRule($rule)
        }
        Set-Acl -LiteralPath $_.FullName -AclObject $child
    }
} else {
    # 🔴 Créé AVEC ses droits, en un seul appel : un New-Item suivi d'un Set-Acl
    # laisserait une fenêtre où le dossier hérite « Utilisateurs : créer des
    # fichiers » de ProgramData, et un compte ordinaire y poserait ce qu'il veut.
    [void][IO.Directory]::CreateDirectory($ROOT, $acl)
    if (@(Get-ChildItem -LiteralPath $ROOT -Force).Count -gt 0) {
        Stop-Install "$ROOT, à peine créé, n'est pas vide : quelqu'un y a écrit. Le supprimer, puis relancer."
    }
}

# ----------------------------------------------------------------------
# 2. L'agent, copié en UTF-8 avec BOM (PowerShell 5.1 lit sinon en ANSI).
# ----------------------------------------------------------------------
$source = Join-Path $PSScriptRoot "symbifox-hostd.ps1"
$text = [IO.File]::ReadAllText($source, [Text.Encoding]::UTF8)
[IO.File]::WriteAllText($AGENT, $text, (New-Object Text.UTF8Encoding $true))

# ----------------------------------------------------------------------
# 3. L'enrôlement : le code à usage unique contre le jeton de la machine.
# ----------------------------------------------------------------------
$enrol = @("-NoProfile", "-ExecutionPolicy", "Bypass", "-File", $AGENT, "enrol",
           "-Url", $Url, "-Code", $Code)
if ($AllowHttp) { $enrol += "-AllowHttp" }
& powershell.exe @enrol
if ($LASTEXITCODE -ne 0) {
    Write-Error "L'enrôlement a échoué : rien n'a été planifié."
    exit 1
}

# ----------------------------------------------------------------------
# 4. Les tâches planifiées, sous SYSTEM.
# La sortie de chaque passe va dans un journal, écrasé à chaque passe (la
# dernière seulement, comme `journalctl -n`) : l'issue d'un ordre, elle, est
# déjà rapportée à Symbifox.
# ----------------------------------------------------------------------
function New-AgentAction([string]$Sub) {
    $log = Join-Path $ROOT "$Sub.log"
    # Chemins ABSOLUS, et pas de dossier de travail : cmd.exe cherche d'abord un
    # « powershell.exe » dans le dossier courant.
    $ps = Join-Path $env:SystemRoot "System32\WindowsPowerShell\v1.0\powershell.exe"
    $arg = "/c `"`"$ps`" -NoProfile -NonInteractive -ExecutionPolicy Bypass " +
           "-File `"$AGENT`" $Sub > `"$log`" 2>&1`""
    return New-ScheduledTaskAction -Execute (Join-Path $env:SystemRoot "System32\cmd.exe") -Argument $arg
}

$system = New-ScheduledTaskPrincipal -UserId "S-1-5-18" -LogonType ServiceAccount -RunLevel Highest

# Le relevé : chaque jour à midi (un poste de travail est rarement allumé à
# 3 h), plus au démarrage. StartWhenAvailable rattrape une passe manquée
# machine éteinte, comme Persistent=true du minuteur systemd.
$daily = New-ScheduledTaskTrigger -Daily -At "12:00" -RandomDelay (New-TimeSpan -Minutes 15)
$boot = New-ScheduledTaskTrigger -AtStartup
$boot.Delay = "PT3M"
$reportSettings = New-ScheduledTaskSettingsSet -StartWhenAvailable -AllowStartIfOnBatteries `
    -DontStopIfGoingOnBatteries -ExecutionTimeLimit (New-TimeSpan -Hours 1) `
    -MultipleInstances IgnoreNew
Register-ScheduledTask -TaskPath $TASKS -TaskName "Relevé" -Action (New-AgentAction "report") `
    -Trigger @($daily, $boot) -Principal $system -Settings $reportSettings -Force `
    -Description "Symbifox : relevé quotidien de l'état des mises à jour (lecture seule)." | Out-Null

# L'interrogation : aux 5 minutes. ⚠️ Quatre heures de plafond : une
# cumulative de Windows Update peut durer une heure, et la couper en plein
# milieu laisse la machine pire qu'avant. IgnoreNew : jamais deux à la fois.
$every = New-ScheduledTaskTrigger -Once -At (Get-Date).AddMinutes(1) `
    -RepetitionInterval (New-TimeSpan -Minutes 5)
$pollSettings = New-ScheduledTaskSettingsSet -StartWhenAvailable -AllowStartIfOnBatteries `
    -DontStopIfGoingOnBatteries -ExecutionTimeLimit (New-TimeSpan -Hours 4) `
    -MultipleInstances IgnoreNew
Register-ScheduledTask -TaskPath $TASKS -TaskName "Interrogation" -Action (New-AgentAction "poll") `
    -Trigger $every -Principal $system -Settings $pollSettings -Force `
    -Description "Symbifox : demande un ordre de mise à jour, et l'exécute si apply-allowed existe." | Out-Null

# Comme sous Linux : l'interrogation ne s'allume que là où le consentement
# existe DÉJÀ.
if (Test-Path -LiteralPath $FLAG) {
    Enable-ScheduledTask -TaskPath $TASKS -TaskName "Interrogation" | Out-Null
} else {
    Disable-ScheduledTask -TaskPath $TASKS -TaskName "Interrogation" | Out-Null
}

# ----------------------------------------------------------------------
# 5. Le premier relevé passe par la TÂCHE, pas par la commande nue : c'est le
# seul moyen de voir ce que SYSTEM peut vraiment lire (winget, en particulier,
# n'est pas sur le PATH de SYSTEM). Un relevé lancé à la main réussirait même
# quand la tâche échoue, et confirmerait une installation qui ne marche pas.
# ----------------------------------------------------------------------
Write-Output ""
Write-Output "Premier relevé, par la tâche planifiée (Windows Update peut prendre quelques minutes)..."
Start-ScheduledTask -TaskPath $TASKS -TaskName "Relevé"
Start-Sleep -Seconds 5
$deadline = (Get-Date).AddMinutes(20)
while ((Get-ScheduledTask -TaskPath $TASKS -TaskName "Relevé").State -eq "Running" -and (Get-Date) -lt $deadline) {
    Start-Sleep -Seconds 5
}
$info = Get-ScheduledTaskInfo -TaskPath $TASKS -TaskName "Relevé"
$log = Join-Path $ROOT "report.log"
if (Test-Path $log) { Get-Content -LiteralPath $log -Encoding UTF8 | Write-Output }
if ($info.LastTaskResult -ne 0) {
    Write-Warning "Le premier relevé a ÉCHOUÉ (code $($info.LastTaskResult)). Journal : $log"
}
Write-Output ""
Write-Output "⚠️  Relire la ligne ci-dessus : si elle dit « compte INCONNU », Windows Update"
Write-Output "    ou winget n'a pas répondu sous SYSTEM et la machine ne sera pas suivie."
Write-Output "    Un compte chiffré = c'est bon."
Write-Output ""
Write-Output "Le relevé est en place."
if (Test-Path -LiteralPath $FLAG) {
    Write-Output "L'application à distance est OUVERTE : l'agent interroge Symbifox aux"
    Write-Output "5 minutes. Pour la refermer, sur CETTE machine, en administrateur :"
    Write-Output "    Remove-Item '$FLAG'"
    Write-Output "    Disable-ScheduledTask -TaskPath '$TASKS' -TaskName 'Interrogation'"
} else {
    Write-Output "L'application à distance reste FERMÉE tant que"
    Write-Output "$FLAG n'existe pas sur cette machine."
    Write-Output "Pour l'ouvrir, ici et à la main, en administrateur :"
    Write-Output "    New-Item -ItemType File '$FLAG'"
    Write-Output "    Enable-ScheduledTask -TaskPath '$TASKS' -TaskName 'Interrogation'"
}
