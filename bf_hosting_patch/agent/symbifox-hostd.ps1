# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).
<#
symbifox-hostd.ps1 : l'agent Windows de bf_hosting_patch.

Le pendant de l'agent Linux `symbifox-hostd`, sur le MÊME contrat : mêmes
routes, mêmes champs, mêmes codes de refus (77 consentement, 78 mauvais
destinataire, 76 refus de portée, 75 compte inconnu). La machine parle, le
centre écoute : rien n'écoute sur un port, rien ne tourne en permanence.

    symbifox-hostd.ps1 enrol -Url URL -Code CODE [-AllowHttp]
    symbifox-hostd.ps1 report      relève et POSTe
    symbifox-hostd.ps1 show        relève et imprime, sans rien envoyer
    symbifox-hostd.ps1 poll        demande un ordre, et l'exécute

🔴 Deux sources, jamais une seule. winget connaît les APPLICATIONS et ignore
tout de la sécurité. Windows Update connaît le SYSTÈME et ses correctifs de
sécurité. Un agent qui ne lirait que winget rendrait « 0 de sécurité » sur une
machine en retard de six mois de correctifs, exactement le mensonge que le
module existe pour empêcher. `pending_security_count` ne vient donc QUE de
Windows Update.

⚠️ La fin de support n'est publiée nulle part sur la machine : elle vit dans
le calendrier de Microsoft. Choix de conception : « inconnue »,
et aucune date codée en dur.

⚠️ `poll` est la SEULE sous-commande qui modifie la machine. Elle refuse si
C:\ProgramData\Symbifox\apply-allowed n'existe pas, OU si le dossier qui le
porte laisse un compte ordinaire y écrire : un consentement que n'importe qui
peut poser n'en est pas un.

PowerShell 5.1 (livré avec Windows), aucune dépendance. ⚠️ Ce fichier DOIT
rester en UTF-8 AVEC BOM : sans lui, PowerShell 5.1 le lit en ANSI et chaque
accent des messages devient deux caractères.
#>
[CmdletBinding()]
param(
    [Parameter(Position = 0, Mandatory = $true)]
    [ValidateSet("enrol", "report", "show", "poll")]
    [string]$Command,
    [string]$Url,
    [string]$Code,
    [switch]$AllowHttp
)

$ErrorActionPreference = "Stop"
Set-StrictMode -Version 2.0

$VERSION = "1.2.1"
$ROOT = Join-Path $env:ProgramData "Symbifox"
$CONF_PATH = if ($env:SYMBIFOX_CONF) { $env:SYMBIFOX_CONF } else { Join-Path $ROOT "hostd.conf" }
$APPLY_FLAG = Join-Path $ROOT "apply-allowed"
$TIMEOUT_SECONDS = 30
$MAX_ORDER_AGE_HOURS = 24
# Ce qu'un nom de paquet reçu du serveur a le droit d'être : un numéro KB ou un
# identifiant winget. 🔴 Jamais un tiret en tête, une espace ni un guillemet :
# « a" "--override" "… » deviendrait une OPTION de winget, qui choisit alors les
# arguments de l'installateur, exécuté sous SYSTEM. Le serveur refuse la même
# chose ; l'agent ne s'y fie pas, il refuse de son côté.
# Pas de tiret final (« paquet- » retire un paquet chez apt-get), [0-9] et non \d.
$PACKAGE_NAME = '^(KB[0-9]{4,8}|[A-Za-z0-9][A-Za-z0-9._+:@~-]{0,127}(?<!-))\z'

# Catégories de Windows Update, par identifiant : les NOMS sont traduits
# (« Mises à jour de la sécurité » sur un poste français), les GUID non.
$WU_SECURITY = "0fa1201d-4330-4fa8-8ae9-b877473b6441"   # Security Updates
$WU_CRITICAL = "e6cf1350-c01b-414d-a61f-263d14d133b4"   # Critical Updates

# PowerShell 5.1 négocie encore TLS 1.0 par défaut, que le serveur refuse.
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
# La sortie de l'agent part dans le journal de la tâche planifiée : en UTF-8,
# sinon les accents arrivent en points d'interrogation.
try { [Console]::OutputEncoding = [Text.Encoding]::UTF8 } catch { }


# ----------------------------------------------------------------------
# Petites aides
# ----------------------------------------------------------------------
function Utc([datetime]$When) {
    return $When.ToUniversalTime().ToString("yyyy-MM-dd HH:mm:ss",
        [Globalization.CultureInfo]::InvariantCulture)
}

function Get-RegValue([string]$Path, [string]$Name) {
    try {
        $item = Get-ItemProperty -Path $Path -Name $Name -ErrorAction Stop
        return $item.$Name
    } catch {
        return $null
    }
}

function Write-Err([string]$Message) {
    [Console]::Error.WriteLine($Message)
}

function Say([string]$Message) {
    # 🔴 PAS Write-Output : dans une fonction, Write-Output ne s'imprime pas,
    # il s'AJOUTE à la valeur de retour. `exit (Main)` recevait alors un
    # tableau, et l'agent sortait en code 0 sans avoir rien imprimé (mesuré). On écrit donc directement sur la console.
    [Console]::Out.WriteLine($Message)
}


# ----------------------------------------------------------------------
# Identité
# ----------------------------------------------------------------------
function Get-MachineId {
    # L'identité de l'INSTALLATION. Un poste en double amorçage a un Windows et
    # un Linux sur le même matériel : deux systèmes, une machine.
    $value = Get-RegValue "HKLM:\SOFTWARE\Microsoft\Cryptography" "MachineGuid"
    if ($value) { return [string]$value }
    return ""
}

function Get-MachineUuid {
    # L'identité de la MACHINE, la même que lit le Linux du même poste dans
    # /sys/class/dmi/id/product_uuid : c'est ce qui rattache les deux côtés
    # d'un double amorçage à une seule fiche.
    try {
        $uuid = (Get-CimInstance -ClassName Win32_ComputerSystemProduct).UUID
    } catch {
        return $null
    }
    if (-not $uuid) { return $null }
    # Les deux valeurs « non renseigné » des fabricants.
    if ($uuid -match '^(0{8}-0{4}-0{4}-0{4}-0{12}|F{8}-F{4}-F{4}-F{4}-F{12})$') {
        return $null
    }
    # ⚠️ En minuscules : Linux lit le DMI en minuscules, Windows le rend en
    # majuscules. Sans ça, les deux côtés d'un même poste ne se reconnaissent pas.
    return $uuid.ToLowerInvariant()
}

function Get-OsRelease {
    # 🔴 PAS la clé ProductName du registre : sur Windows 11 elle dit encore
    # « Windows 10 Pro ». Caption de WMI dit vrai.
    $caption = ""
    try { $caption = (Get-CimInstance -ClassName Win32_OperatingSystem).Caption } catch { }
    $display = Get-RegValue "HKLM:\SOFTWARE\Microsoft\Windows NT\CurrentVersion" "DisplayVersion"
    $text = ($caption -replace '^Microsoft\s+', '').Trim()
    if ($display) { $text = "$text $display" }
    return $text.Trim()
}

function Get-Build {
    # Le pendant du noyau : 10.0.<build>.<UBR>. L'UBR est ce qui monte à chaque
    # mise à jour cumulative ; c'est lui qui dit si le correctif du mois est
    # CHARGÉ.
    $nt = "HKLM:\SOFTWARE\Microsoft\Windows NT\CurrentVersion"
    $build = Get-RegValue $nt "CurrentBuild"
    $ubr = Get-RegValue $nt "UBR"
    if (-not $build) { return "" }
    if ($null -ne $ubr) { return "10.0.$build.$ubr" }
    return "10.0.$build"
}

function Get-BootTime {
    try {
        $boot = (Get-CimInstance -ClassName Win32_OperatingSystem).LastBootUpTime
        return Utc $boot
    } catch {
        return $null
    }
}


# ----------------------------------------------------------------------
# Redémarrage
# ----------------------------------------------------------------------
function Get-RebootState {
    # Rend @(requis, depuis, raisons). Trois témoins, et on dit LEQUEL parle.
    # ⚠️ PendingFileRenameOperations est volontairement ignoré : antivirus et
    # installeurs l'écrivent à longueur de journée, et une machine qui
    # « réclame » un redémarrage tous les jours finit par ne plus être crue.
    $reasons = New-Object System.Collections.Generic.List[string]
    if (Test-Path "HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\WindowsUpdate\Auto Update\RebootRequired") {
        $reasons.Add("Windows Update")
    }
    if (Test-Path "HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Component Based Servicing\RebootPending") {
        $reasons.Add("maintenance des composants (CBS)")
    }
    try {
        $info = New-Object -ComObject Microsoft.Update.SystemInfo
        if ($info.RebootRequired -and -not $reasons.Contains("Windows Update")) {
            $reasons.Add("Windows Update")
        }
    } catch { }
    return @(($reasons.Count -gt 0), $null, ($reasons -join ", "))
}


# ----------------------------------------------------------------------
# Windows Update : le système, et la seule source de la sécurité
# ----------------------------------------------------------------------
function Test-WuSecurity($Update) {
    foreach ($category in $Update.Categories) {
        $id = ([string]$category.CategoryID).ToLowerInvariant()
        if ($id -eq $WU_SECURITY -or $id -eq $WU_CRITICAL) { return $true }
    }
    # Une sévérité MSRC n'est posée que sur un correctif de sécurité.
    return [bool]$Update.MsrcSeverity
}

function Search-WindowsUpdate {
    # Rend une liste d'objets COM, ou $null si on n'a PAS PU compter.
    # 🔴 Une recherche qui échoue (service arrêté, réseau coupé, WSUS
    # injoignable) lève ou rend un code d'échec : dans les deux cas le compte
    # devient INCONNU, jamais zéro.
    # ⚠️ BrowseOnly=0 : les mises à jour « facultatives » (aperçus des
    # cumulatives) ne s'installent jamais seules ; les compter laisserait la
    # machine en retard pour toujours alors qu'elle est à jour.
    try {
        $session = New-Object -ComObject Microsoft.Update.Session
        $session.ClientApplicationID = "symbifox-hostd"
        $searcher = $session.CreateUpdateSearcher()
        $result = $searcher.Search("IsInstalled=0 and IsHidden=0 and BrowseOnly=0 and Type='Software'")
    } catch {
        return $null
    }
    # 2 = réussi. 3 = « réussi avec erreurs » : une partie des sources n'a pas
    # répondu, le compte est donc partiel, donc inconnu.
    if ($result.ResultCode -ne 2) { return $null }
    $list = New-Object System.Collections.ArrayList
    foreach ($update in $result.Updates) { [void]$list.Add($update) }
    return ,$list
}

function ConvertTo-WuPackage($Update) {
    $kb = ""
    foreach ($id in $Update.KBArticleIDs) { $kb = "KB$id"; break }
    return @{
        name              = [string]$Update.Title
        version_candidate = $kb
        origin            = "Windows Update"
        is_security       = (Test-WuSecurity $Update)
    }
}


# ----------------------------------------------------------------------
# winget : les applications
# ----------------------------------------------------------------------
function Find-Winget {
    # Dans une session ordinaire, winget est sur le PATH par un alias
    # d'exécution. 🔴 Sous SYSTEM (la tâche planifiée), il n'y est PAS : il faut
    # aller chercher l'exécutable dans le paquet App Installer lui-même.
    $command = Get-Command winget.exe -ErrorAction SilentlyContinue
    if ($command) { return $command.Source }
    $base = Join-Path $env:ProgramFiles "WindowsApps"
    $found = Get-ChildItem -Path $base -Filter "Microsoft.DesktopAppInstaller_*_x64__8wekyb3d8bbwe" `
        -Directory -ErrorAction SilentlyContinue |
        Sort-Object { [version](($_.Name -split '_')[1]) } -Descending |
        ForEach-Object { Join-Path $_.FullName "winget.exe" } |
        Where-Object { Test-Path $_ } |
        Select-Object -First 1
    return $found
}

function Invoke-Winget([string[]]$Arguments, [int]$TimeoutSeconds = 600) {
    # Rend @(code, sortie nettoyée, sortie BRUTE). Le code -1 veut dire « pas
    # pu lancer ». 🔴 La lecture du tableau se fait sur la sortie BRUTE :
    # nettoyée, elle avait déjà perdu ses lignes une fois (mesuré), et le tableau vide se lisait « 0 application ».
    # Un guillemet fermerait l'argument cité plus bas et en ouvrirait un autre.
    foreach ($a in $Arguments) {
        if ($a -match '"') { return @(-1, "argument refusé (guillemet) : $a", "") }
    }
    $exe = Find-Winget
    if (-not $exe) { return @(-1, "winget introuvable sur cette machine", "") }
    $info = New-Object System.Diagnostics.ProcessStartInfo
    $info.FileName = $exe
    $info.Arguments = ($Arguments | ForEach-Object {
        if ($_ -match '\s') { '"' + $_ + '"' } else { $_ } }) -join ' '
    $info.UseShellExecute = $false
    # 🔴 Sous SYSTEM, winget.exe sort en 0xC0000135 (DLL introuvable, code
    # -1073741515) sans rien imprimer : le runtime C++ qu'il charge vit dans le
    # paquet VCLibs.140.00.UWPDesktop, que la session d'un usager lui fournit et
    # que SYSTEM n'a pas. Mesuré : la source winget tombait,
    # et le relevé passait en « compte inconnu ». On met donc ce dossier en tête
    # du PATH du seul processus winget.
    $vclibs = Get-ChildItem -Path (Join-Path $env:ProgramFiles "WindowsApps") `
        -Filter "Microsoft.VCLibs.140.00.UWPDesktop_*_x64__8wekyb3d8bbwe" -Directory `
        -ErrorAction SilentlyContinue |
        Sort-Object { [version](($_.Name -split '_')[1]) } -Descending |
        Select-Object -First 1
    if ($vclibs) {
        $info.EnvironmentVariables["PATH"] = $vclibs.FullName + ";" + $info.EnvironmentVariables["PATH"]
    }
    $info.RedirectStandardOutput = $true
    $info.RedirectStandardError = $true
    $info.CreateNoWindow = $true
    $info.StandardOutputEncoding = [Text.Encoding]::UTF8
    try {
        $process = [Diagnostics.Process]::Start($info)
    } catch {
        return @(-1, "winget n'a pas pu démarrer : $($_.Exception.Message)", "")
    }
    $stdout = $process.StandardOutput.ReadToEndAsync()
    $stderr = $process.StandardError.ReadToEndAsync()
    if (-not $process.WaitForExit($TimeoutSeconds * 1000)) {
        try { $process.Kill() } catch { }
        return @(124, "winget a dépassé $TimeoutSeconds s et a été arrêté", "")
    }
    $raw = $stdout.Result + $stderr.Result
    return @($process.ExitCode, (Remove-WingetNoise $raw), $raw)
}

function Remove-WingetNoise([string]$Text) {
    # winget dessine des roues (- \ | /) et des barres (█▒) en réécrivant la
    # ligne par retours chariot. Dans la sortie rapportée à Odoo, une
    # application de 2 Mo faisait 3 000 caractères de barres, et l'erreur
    # utile se perdait au milieu. Ne garder, de chaque ligne, que ce qui suit
    # le dernier retour chariot, et jeter ce qui n'est que dessin.
    # 🔴 `\r?\n`, pas `\n` : winget finit ses lignes en CRLF. Coupées au
    # seul `\n`, elles gardaient leur `\r` final, « ce qui suit le dernier
    # retour chariot » était vide, et TOUTE la sortie devenait blanche.
    $kept = foreach ($line in ($Text -split "`r?`n")) {
        $last = $line.Substring($line.LastIndexOf("`r") + 1).TrimEnd()
        # 🔴 UN SEUL caractère de roue, jamais « que des tirets » : la ligne de
        # tirets sous les intitulés du tableau en est faite, et la jeter
        # faisait lire « 0 application » sans rien dire. Les lignes vides
        # restent aussi : c'est elles qui ferment un tableau.
        if ($last -match '^\s*[-\\|/]\s*$') { continue }
        if ($last -match '[█▒]') { continue }
        $last
    }
    return ($kept -join "`n")
}

function ConvertFrom-WingetTable([string]$Text) {
    # Lire le tableau de `winget upgrade` SANS dépendre de la langue.
    #
    # Les intitulés sont traduits (« Nom », « Disponible »...), mais la forme
    # ne l'est pas : une ligne d'intitulés, une ligne de tirets, puis une ligne
    # par application. Les colonnes se lisent aux POSITIONS des intitulés, dans
    # l'ordre Nom, Id, Version, Disponible, Source.
    #
    # Rend une liste, ou $null si la forme n'est pas celle attendue : 🔴 un
    # tableau qu'on ne sait pas lire n'est pas un tableau vide.
    $lines = $Text -split "`r?`n" | ForEach-Object {
        # winget dessine une roue de progression avec des retours chariot : ne
        # garder que ce qui suit le dernier.
        $_.Substring($_.LastIndexOf("`r") + 1)
    }
    $dash = -1
    for ($i = 1; $i -lt $lines.Count; $i++) {
        if ($lines[$i] -match '^-{10,}\s*$') { $dash = $i; break }
    }
    $list = New-Object System.Collections.ArrayList
    if ($dash -lt 0) {
        # Pas de tableau : rien à mettre à jour, et winget le dit en UNE phrase
        # (« No installed package found matching input criteria. », mesuré
        # sous SYSTEM), précédée au plus d'un avertissement de source.
        # 🔴 Plus que ça sans tableau, c'est une sortie qu'on ne sait pas lire :
        # INCONNU, jamais zéro. C'est exactement ainsi que le zéro muet était
        # passé une fois (des lignes vidées par un mauvais découpage).
        $meaningful = @($lines | Where-Object { $_.Trim() -and $_ -notmatch '^\s*[-\\|/]\s*$' })
        if ($meaningful.Count -gt 3) { return $null }
        return ,$list
    }
    $header = $lines[$dash - 1]
    $starts = New-Object System.Collections.Generic.List[int]
    foreach ($m in [regex]::Matches($header, '(?<=^|\s)\S')) { $starts.Add($m.Index) }
    if ($starts.Count -lt 4) { return $null }

    for ($i = $dash + 1; $i -lt $lines.Count; $i++) {
        $line = $lines[$i]
        if (-not $line.Trim()) { break }   # le tableau finit à la première ligne vide
        if ($line.Length -lt $starts[3]) { continue }   # pied : « 3 mises à niveau disponibles. »
        $cells = @()
        for ($c = 0; $c -lt $starts.Count; $c++) {
            $from = $starts[$c]
            if ($from -ge $line.Length) { $cells += ""; continue }
            $to = if ($c + 1 -lt $starts.Count) { [Math]::Min($starts[$c + 1], $line.Length) } else { $line.Length }
            $cells += $line.Substring($from, $to - $from).Trim()
        }
        if (-not $cells[1] -or -not $cells[3]) { return $null }
        [void]$list.Add(@{
            name              = $cells[1]
            version_installed = $cells[2]
            version_candidate = $cells[3]
            origin            = if ($starts.Count -ge 5 -and $cells[4]) { "winget ($($cells[4]))" } else { "winget" }
            # winget ne sait rien de la sécurité : dire « non » serait faux, on
            # ne dit rien, comme pour Arch.
            is_security       = $false
        })
    }
    return ,$list
}

function Get-WingetPending {
    # `winget upgrade` rend 0 quand la liste est lue, qu'elle soit vide ou non.
    # 🔴 `--source winget` : sans lui, winget interroge AUSSI le Microsoft
    # Store, dont le certificat a été refusé à l'essai (0x8A15005E, « the server
    # certificate did not match any of the expected values ») ; l'application
    # entière échouait pour une source dont l'agent n'a pas besoin. Les
    # applications du Store se mettent à jour par le Store.
    $out = Invoke-Winget @("upgrade", "--source", "winget",
                           "--accept-source-agreements", "--disable-interactivity")
    if ($out[0] -ne 0) { return $null }
    return ConvertFrom-WingetTable $out[2]
}


# ----------------------------------------------------------------------
# Le MODE de la mise à jour automatique, jamais sa présence
# ----------------------------------------------------------------------
function Get-AutoUpdate {
    # Rend @(mode, détail). Le mode décrit le SYSTÈME (Windows Update) ;
    # winget n'a aucune mise à jour automatique, et le détail le dit.
    $apps = "Applications winget : aucune mise à jour automatique."
    # ⚠️ Sous SYSTEM (la tâche planifiée), winget ne voit que les applications
    # installées pour TOUTE la machine. Celles qu'un usager a installées pour
    # lui seul (Microsoft Store, profil) n'y figurent pas : mesuré
    # sur une machine d'essai, 6 applications en session d'administrateur, 0 sous SYSTEM, puis
    # 7-Zip vu par les deux une fois installé pour la machine. Le dire, pour
    # qu'un « 0 application » ne se lise pas comme « tout est à jour ».
    $me = [Security.Principal.WindowsIdentity]::GetCurrent().User.Value
    if ($me -eq "S-1-5-18") {
        $apps += " Lues sous SYSTEM : applications installées pour la machine seulement, pas celles installées par un usager pour lui seul."
    }
    try {
        $service = Get-Service -Name wuauserv -ErrorAction Stop
        if ($service.StartType -eq "Disabled") {
            return @("off", "Service Windows Update désactivé. $apps")
        }
    } catch { }

    $pause = Get-RegValue "HKLM:\SOFTWARE\Microsoft\WindowsUpdate\UX\Settings" "PauseUpdatesExpiryTime"
    if ($pause) {
        try {
            $until = [datetime]::Parse($pause, [Globalization.CultureInfo]::InvariantCulture,
                [Globalization.DateTimeStyles]::AdjustToUniversal)
            if ($until -gt (Get-Date).ToUniversalTime()) {
                return @("off", "Windows Update en pause jusqu'au $($until.ToString('yyyy-MM-dd')). $apps")
            }
        } catch { }
    }

    $policy = "HKLM:\SOFTWARE\Policies\Microsoft\Windows\WindowsUpdate\AU"
    if ((Get-RegValue $policy "NoAutoUpdate") -eq 1) {
        return @("off", "Stratégie : mises à jour automatiques désactivées (NoAutoUpdate). $apps")
    }
    $options = Get-RegValue $policy "AUOptions"
    switch ($options) {
        2 { return @("off", "Stratégie : avertir avant le téléchargement (AUOptions 2). $apps") }
        3 { return @("download", "Stratégie : téléchargement automatique, installation à la main (AUOptions 3). $apps") }
        4 { return @("all", "Stratégie : téléchargement et installation automatiques (AUOptions 4). $apps") }
        5 { return @("unknown", "Stratégie : l'administrateur local choisit (AUOptions 5). $apps") }
    }
    return @("all", "Windows Update automatique, réglage par défaut de Windows (aucune stratégie). $apps")
}


# ----------------------------------------------------------------------
# Disque
# ----------------------------------------------------------------------
function Get-DiskPct {
    try {
        $disk = Get-CimInstance -ClassName Win32_LogicalDisk -Filter "DeviceID='$($env:SystemDrive)'"
    } catch {
        return $null
    }
    if (-not $disk -or -not $disk.Size) { return $null }
    return [int][Math]::Round(100 * ($disk.Size - $disk.FreeSpace) / $disk.Size)
}


# ----------------------------------------------------------------------
# Le consentement, et ses droits
# ----------------------------------------------------------------------
function Test-RootLocked {
    # Vrai si seuls SYSTEM et les administrateurs peuvent écrire dans le
    # dossier de l'agent.
    # 🔴 Par défaut, C:\ProgramData laisse « Utilisateurs » CRÉER des fichiers
    # dans ses sous-dossiers. Sans ce contrôle, n'importe quel compte de la
    # machine pourrait poser apply-allowed, et ouvrir à Symbifox une machine
    # dont l'administrateur n'a rien accordé.
    if (-not (Test-Path $ROOT)) { return $false }
    $allowed = @("S-1-5-18", "S-1-5-32-544")   # SYSTEM, Administrateurs
    # 🔴 Un dossier qui est un LIEN (jonction) se remplace par un autre, et un
    # dossier créé par un compte ordinaire AVANT l'installation reste à lui :
    # son propriétaire peut réécrire les droits. Les droits ne suffisent donc
    # pas, il faut aussi le propriétaire.
    $item = Get-Item -LiteralPath $ROOT -Force
    if ($item.Attributes -band [IO.FileAttributes]::ReparsePoint) { return $false }
    $acl = Get-Acl -LiteralPath $ROOT
    try {
        $owner = $acl.GetOwner([Security.Principal.SecurityIdentifier]).Value
    } catch {
        return $false
    }
    if ($allowed -notcontains $owner) { return $false }
    $write = [Security.AccessControl.FileSystemRights]"Write, Modify, FullControl, CreateFiles, AppendData, TakeOwnership, ChangePermissions"
    foreach ($rule in $acl.Access) {
        if ($rule.AccessControlType -ne "Allow") { continue }
        if (([int]$rule.FileSystemRights -band [int]$write) -eq 0) { continue }
        try {
            $sid = $rule.IdentityReference.Translate([Security.Principal.SecurityIdentifier]).Value
        } catch {
            return $false
        }
        if ($allowed -notcontains $sid) { return $false }
    }
    return $true
}

function Test-ApplyAllowed {
    # Lu sur le disque à CHAQUE fois, jamais mis en cache, jamais déduit de ce
    # que le serveur a répondu : effacer le fichier doit suffire à tout arrêter.
    if (-not (Test-Path -LiteralPath $APPLY_FLAG -PathType Leaf)) { return $false }
    $flag = Get-Item -LiteralPath $APPLY_FLAG -Force
    if ($flag.Attributes -band [IO.FileAttributes]::ReparsePoint) { return $false }
    return (Test-RootLocked)
}


# ----------------------------------------------------------------------
# Le relevé
# ----------------------------------------------------------------------
function Get-Pending {
    # Rend @(liste des mises à jour Windows Update, liste winget, paquets).
    # Chaque source peut être $null (« pas pu compter ») indépendamment.
    $wu = Search-WindowsUpdate
    $apps = Get-WingetPending
    $packages = New-Object System.Collections.ArrayList
    if ($null -ne $wu) { foreach ($u in $wu) { [void]$packages.Add((ConvertTo-WuPackage $u)) } }
    if ($null -ne $apps) { foreach ($a in $apps) { [void]$packages.Add($a) } }
    return @($wu, $apps, $packages)
}

function Get-Collect {
    $pending = Get-Pending
    $wu = $pending[0]; $apps = $pending[1]; $packages = $pending[2]
    # 🔴 Le compte n'est connu que si LES DEUX sources ont répondu. Un winget
    # absent rend le total faux même quand Windows Update a répondu : la
    # machine est alors aveugle, et quelqu'un va voir.
    $counted = ($null -ne $wu) -and ($null -ne $apps)
    $reboot = Get-RebootState
    $build = Get-Build
    $auto = Get-AutoUpdate
    $security = 0
    foreach ($p in $packages) { if ($p.is_security) { $security++ } }
    return [ordered]@{
        agent_version          = $VERSION
        machine_id             = Get-MachineId
        os_family              = "windows"
        hostname               = $env:COMPUTERNAME
        os_release             = Get-OsRelease
        kernel_running         = $build
        kernel_installed       = $build
        boot_time              = Get-BootTime
        reboot_required        = [bool]$reboot[0]
        reboot_pending_since   = $reboot[1]
        reboot_packages        = $reboot[2]
        package_manager        = "winget"
        pending_known          = $counted
        pending_count          = if ($counted) { $packages.Count } else { 0 }
        # Le compte de sécurité ne vient QUE de Windows Update, mais il suit le
        # même sort que le total : un relevé dont le total est inconnu ne porte
        # aucun chiffre qu'on pourrait lire comme une mesure.
        pending_security_count = if ($counted) { $security } else { 0 }
        auto_update_mode       = $auto[0]
        auto_update_detail     = $auto[1]
        disk_root_pct          = Get-DiskPct
        disk_boot_pct          = Get-DiskPct
        os_support_end         = $null
        os_support_state       = "unknown"
        apply_allowed          = Test-ApplyAllowed
        packages               = [object[]]$packages.ToArray()
        # Hors contrat (le serveur ignore ce qu'il ne connaît pas) : lisible
        # dans le relevé brut, pour savoir QUELLE source a manqué.
        sources                = [ordered]@{
            windows_update = if ($null -ne $wu) { "ok" } else { "échec" }
            winget         = if ($null -ne $apps) { "ok" } else { "échec" }
        }
    }
}


# ----------------------------------------------------------------------
# Transport
# ----------------------------------------------------------------------
Add-Type -AssemblyName System.Net.Http

function Send-Json([string]$BaseUrl, [string]$Path, $Body, [string]$Token, [string]$Method = "POST") {
    # Rend toujours un objet { ok, ... } : une réponse HTTP d'erreur est LUE,
    # pas levée, pour que le message du serveur arrive jusqu'au journal.
    $client = New-Object System.Net.Http.HttpClient
    $client.Timeout = [TimeSpan]::FromSeconds($TIMEOUT_SECONDS)
    try {
        $request = New-Object System.Net.Http.HttpRequestMessage ([System.Net.Http.HttpMethod]::new($Method)), ($BaseUrl.TrimEnd("/") + $Path)
        if ($Token) {
            $request.Headers.Authorization = New-Object System.Net.Http.Headers.AuthenticationHeaderValue "Bearer", $Token
        }
        if ($Method -eq "POST") {
            $json = ConvertTo-Json -InputObject $Body -Depth 6 -Compress
            $request.Content = New-Object System.Net.Http.StringContent $json, ([Text.Encoding]::UTF8), "application/json"
        }
        $response = $client.SendAsync($request).GetAwaiter().GetResult()
        $text = $response.Content.ReadAsStringAsync().GetAwaiter().GetResult()
        try {
            return ($text | ConvertFrom-Json)
        } catch {
            return [pscustomobject]@{ ok = $false; error = "HTTP $([int]$response.StatusCode)" }
        }
    } catch {
        $inner = $_.Exception
        while ($inner.InnerException) { $inner = $inner.InnerException }
        return [pscustomobject]@{ ok = $false; error = $inner.Message }
    } finally {
        $client.Dispose()
    }
}

function Read-Conf {
    $conf = @{}
    if (Test-Path -LiteralPath $CONF_PATH) {
        try {
            $raw = Get-Content -LiteralPath $CONF_PATH -Raw -Encoding UTF8 | ConvertFrom-Json
            foreach ($p in $raw.PSObject.Properties) { $conf[$p.Name] = $p.Value }
        } catch { }
    }
    if ($env:SYMBIFOX_URL) { $conf["url"] = $env:SYMBIFOX_URL }
    if ($env:SYMBIFOX_TOKEN) { $conf["token"] = $env:SYMBIFOX_TOKEN }
    return $conf
}

function Save-Conf($Conf) {
    # Le fichier porte le jeton de la machine. Ses droits viennent du dossier
    # (verrouillé par l'installateur) ; on les resserre en plus sur le fichier
    # lui-même, SANS héritage : SYSTEM et Administrateurs seulement.
    if (-not (Test-Path $ROOT)) { New-Item -ItemType Directory -Path $ROOT | Out-Null }
    $json = ConvertTo-Json -InputObject $Conf -Depth 3
    [IO.File]::WriteAllText($CONF_PATH, $json, (New-Object Text.UTF8Encoding $false))
    $acl = New-Object Security.AccessControl.FileSecurity
    $acl.SetAccessRuleProtection($true, $false)
    foreach ($sid in @("S-1-5-18", "S-1-5-32-544")) {
        $who = New-Object Security.Principal.SecurityIdentifier $sid
        $acl.AddAccessRule((New-Object Security.AccessControl.FileSystemAccessRule $who, "FullControl", "Allow"))
    }
    Set-Acl -LiteralPath $CONF_PATH -AclObject $acl
}


# ----------------------------------------------------------------------
# L'application sur commande
# ----------------------------------------------------------------------
function Test-OrderTooOld($Created, [int]$MaxHours) {
    # Illisible = trop vieux. Une date qu'on ne sait pas lire ne doit pas se
    # lire comme « tout fraîche ».
    if (-not $Created) { return $true }
    $text = ([string]$Created).Trim().Replace("T", " ").Split(".")[0]
    $stamp = [datetime]::MinValue
    $ok = [datetime]::TryParseExact($text, "yyyy-MM-dd HH:mm:ss",
        [Globalization.CultureInfo]::InvariantCulture,
        ([Globalization.DateTimeStyles]::AssumeUniversal -bor [Globalization.DateTimeStyles]::AdjustToUniversal),
        [ref]$stamp)
    if (-not $ok) { return $true }
    return ((Get-Date).ToUniversalTime() - $stamp).TotalHours -gt $MaxHours
}

function Install-WuUpdates($Updates) {
    # Rend @(code, sortie). Télécharge puis installe par l'agent de Windows
    # Update lui-même : aucun module tiers.
    $log = New-Object System.Text.StringBuilder
    if ($Updates.Count -eq 0) { return @(0, "Windows Update : rien à installer.") }
    $session = New-Object -ComObject Microsoft.Update.Session
    $session.ClientApplicationID = "symbifox-hostd"
    $collection = New-Object -ComObject Microsoft.Update.UpdateColl
    foreach ($u in $Updates) {
        if (-not $u.EulaAccepted) { try { $u.AcceptEula() } catch { } }
        [void]$collection.Add($u)
        [void]$log.AppendLine("à installer : $($u.Title)")
    }
    try {
        $downloader = $session.CreateUpdateDownloader()
        $downloader.Updates = $collection
        $download = $downloader.Download()
        [void]$log.AppendLine("téléchargement : code $($download.ResultCode)")
        $installer = $session.CreateUpdateInstaller()
        $installer.Updates = $collection
        $result = $installer.Install()
    } catch {
        [void]$log.AppendLine("Windows Update a refusé : $($_.Exception.Message)")
        return @(1, $log.ToString())
    }
    $code = 0
    for ($i = 0; $i -lt $collection.Count; $i++) {
        $r = $result.GetUpdateResult($i).ResultCode
        # 2 = réussi ; 3 = réussi avec erreurs ; le reste est un échec.
        if ($r -ne 2) { $code = 1 }
        [void]$log.AppendLine("$($collection.Item($i).Title) : code $r")
    }
    if ($result.RebootRequired) { [void]$log.AppendLine("redémarrage requis par Windows Update") }
    return @($code, $log.ToString())
}

function Select-WuUpdates([string]$Scope, $All, [string[]]$Names) {
    $chosen = New-Object System.Collections.ArrayList
    foreach ($u in $All) {
        if ($Scope -eq "all") { [void]$chosen.Add($u); continue }
        if ($Scope -eq "security" -and (Test-WuSecurity $u)) { [void]$chosen.Add($u); continue }
        if ($Scope -eq "named") {
            foreach ($id in $u.KBArticleIDs) {
                if ($Names -contains "KB$id") { [void]$chosen.Add($u); break }
            }
        }
    }
    return ,$chosen
}

function Invoke-Order($Conf, $Job) {
    $jobId = $Job.id
    $report = {
        param($State, $ExitCode, $Output, $Changed)
        $body = @{ job_id = $jobId; state = $State }
        if ($null -ne $ExitCode) { $body.exit_code = $ExitCode }
        if ($null -ne $Output) {
            $o = [string]$Output
            # Les dernières lignes : c'est là qu'est l'erreur.
            if ($o.Length -gt 60000) { $o = $o.Substring($o.Length - 60000) }
            $body.output = $o
        }
        if ($null -ne $Changed) { $body.packages_changed = $Changed }
        return (Send-Json $Conf.url "/symbifox/patch/v1/result" $body $Conf.token)
    }

    # 🔴 Le consentement d'abord, avant même de regarder ce qu'on demande.
    if (-not (Test-ApplyAllowed)) {
        $why = if (Test-Path -LiteralPath $APPLY_FLAG) {
            "$ROOT n'est pas verrouillé (un compte ordinaire peut y écrire, il " +
            "n'appartient ni à SYSTEM ni aux Administrateurs, ou c'est un lien) : " +
            "le consentement n'y vaut rien."
        } else {
            "$APPLY_FLAG n'existe pas sur cette machine."
        }
        $message = "refus : $why L'application à distance n'y est pas autorisée."
        Write-Err $message
        [void](& $report "failed" 77 $message $null)
        return 1
    }

    $mine = Get-MachineId
    $target = [string]$Job.machine_id
    # Un ordre sans destinataire n'est pas un ordre pour moi.
    if (-not $target -or -not $mine -or $target -ne $mine) {
        $message = if ($target) { "refus : ordre destiné au système $target, or je suis $mine." } else { "refus : ordre sans système destinataire." }
        Write-Err $message
        [void](& $report "failed" 78 $message $null)
        return 1
    }

    $maxHours = if ($Job.max_age_hours) { [int]$Job.max_age_hours } else { $MAX_ORDER_AGE_HOURS }
    if (Test-OrderTooOld $Job.created $maxHours) {
        $message = "ordre du $($Job.created) périmé : plus de $maxHours heures. Rien n'a été appliqué."
        Write-Err $message
        [void](& $report "expired" $null $message $null)
        return 0
    }

    $scope = [string]$Job.scope
    if ($scope -eq "reboot") {
        if ($Job.reboot_after -eq "if_required" -and -not (Get-RebootState)[0]) {
            $message = "la machine ne réclame pas de redémarrage ; l'ordre demandait « si la machine le demande ». Rien fait."
            [void](& $report "done" 0 $message 0)
            Say $message
            return 0
        }
        [void](& $report "running" $null $null $null)
        [void](& $report "done" 0 "redémarrage demandé par Symbifox." 0)
        Invoke-Reboot "always"
        return 0
    }
    if ($scope -notin @("security", "all", "named")) {
        $message = "refus : portée « $scope » inconnue de cet agent."
        [void](& $report "failed" 76 $message $null)
        Write-Err $message
        return 1
    }

    $names = @()
    foreach ($n in @($Job.packages)) { if ($n) { $names += [string]$n } }
    $bad = @($names | Where-Object { $_ -cnotmatch $PACKAGE_NAME })
    if ($bad.Count -gt 0) {
        $message = "refus : nom de paquet invalide ($(($bad | Select-Object -First 3) -join ', ')). Rien n'a été appliqué."
        [void](& $report "failed" 76 $message $null)
        Write-Err $message
        return 1
    }
    if ($scope -eq "named" -and $names.Count -eq 0) {
        [void](& $report "failed" 76 "refus : aucun paquet nommé." $null)
        return 1
    }

    $before = Get-Pending
    if ($null -eq $before[0]) {
        # Sans Windows Update, impossible de savoir ce qui relève de la sécurité
        # ni ce qui attend : on n'applique rien plutôt que de deviner.
        $message = "Windows Update n'a pas répondu : impossible de savoir ce qui attend. Rien n'a été appliqué."
        [void](& $report "failed" 75 $message $null)
        Write-Err $message
        return 1
    }

    [void](& $report "running" $null $null $null)
    Say "ordre $jobId : portée $scope"
    $output = New-Object System.Text.StringBuilder
    $code = 0

    # 1. Le système.
    $wuNames = @($names | Where-Object { $_ -match '^KB\d+$' })
    $wuChosen = Select-WuUpdates $scope $before[0] $wuNames
    $wu = Install-WuUpdates $wuChosen
    [void]$output.AppendLine($wu[1])
    if ($wu[0] -ne 0) { $code = $wu[0] }

    # 2. Les applications. ⚠️ La portée « sécurité » ne touche à AUCUNE
    # application : winget ne sait pas lesquelles sont de sécurité, et les
    # mettre toutes à jour serait faire autre chose que ce qui a été demandé.
    if ($scope -eq "security") {
        [void]$output.AppendLine("Applications winget : non touchées (winget ne distingue pas la sécurité ; demander « toutes les mises à jour »).")
    } else {
        $common = @("--source", "winget", "--silent", "--accept-package-agreements",
                    "--accept-source-agreements", "--disable-interactivity")
        if ($scope -eq "all") {
            $w = Invoke-Winget (@("upgrade", "--all") + $common) 7200
            [void]$output.AppendLine("winget upgrade --all : code $($w[0])")
            [void]$output.AppendLine($w[1])
            if ($w[0] -ne 0 -and $code -eq 0) { $code = $w[0] }
        } else {
            foreach ($id in @($names | Where-Object { $_ -notmatch '^KB\d+$' })) {
                $w = Invoke-Winget (@("upgrade", "--id", $id, "--exact") + $common) 3600
                [void]$output.AppendLine("winget upgrade --id $id : code $($w[0])")
                [void]$output.AppendLine($w[1])
                if ($w[0] -ne 0 -and $code -eq 0) { $code = $w[0] }
            }
        }
    }

    # Mesuré, pas déduit de la sortie.
    $after = Get-Pending
    $changed = $null
    if ($null -ne $before[0] -and $null -ne $before[1] -and $null -ne $after[0] -and $null -ne $after[1]) {
        $changed = [Math]::Max(0, $before[2].Count - $after[2].Count)
    }
    $state = if ($code -eq 0) { "done" } else { "failed" }
    [void](& $report $state $code $output.ToString() $changed)
    Say ("ordre $jobId terminé : code $code" + $(if ($null -ne $changed) { ", $changed mise(s) à jour en moins" } else { "" }))

    # Un relevé tout de suite après, sinon Odoo garderait les compteurs d'avant
    # jusqu'au lendemain. Un 429 de cadence est sans conséquence.
    $answer = Send-Json $Conf.url "/symbifox/patch/v1/report" (Get-Collect) $Conf.token
    if (-not $answer.ok) { Write-Err "relevé d'après-ordre non pris : $($answer.error)" }

    if ($code -eq 0) { Invoke-Reboot ([string]$Job.reboot_after) }
    return $(if ($code -eq 0) { 0 } else { 1 })
}

function Invoke-Reboot([string]$Mode) {
    # Rapporter d'abord, redémarrer ensuite : l'appelant a déjà rapporté.
    if ($Mode -eq "always") { $wanted = $true }
    elseif ($Mode -eq "if_required") { $wanted = [bool](Get-RebootState)[0] }
    else { return }
    if (-not $wanted) { return }
    Say "redémarrage demandé par l'ordre (dans 2 minutes)"
    # Deux minutes de préavis : un poste de travail a quelqu'un devant lui.
    & shutdown.exe /r /t 120 /d p:2:17 /c "Symbifox : redémarrage pour terminer les mises à jour." | Out-Null
}

function Invoke-Poll($Conf) {
    $answer = Send-Json $Conf.url "/symbifox/patch/v1/poll" @{} $Conf.token
    if (-not $answer.ok) {
        Write-Err "interrogation refusée : $($answer.error)"
        return 1
    }
    if (-not $answer.job) {
        $reason = if ($answer.PSObject.Properties["reason"] -and $answer.reason) { " : $($answer.reason)" } else { "" }
        Say "aucun ordre en attente$reason"
        return 0
    }
    return (Invoke-Order $Conf $answer.job)
}


# ----------------------------------------------------------------------
# Point d'entrée
# ----------------------------------------------------------------------
function Main {
    if ($Command -eq "show") {
        Say (ConvertTo-Json -InputObject (Get-Collect) -Depth 6)
        return 0
    }

    if ($Command -eq "enrol") {
        if (-not $Url -or -not $Code) {
            Write-Err "usage : symbifox-hostd.ps1 enrol -Url URL -Code CODE"
            return 2
        }
        if (-not $Url.StartsWith("https://") -and -not $AllowHttp) {
            Write-Err "refus : l'URL n'est pas en HTTPS et le jeton voyagerait en clair. Ajouter -AllowHttp pour un banc d'essai."
            return 2
        }
        $uuid = Get-MachineUuid
        if (-not $uuid) {
            # Mesuré : une machine virtuelle QEMU rend un UUID
            # tout à zéro. Le taire vaut mieux que de le poser : deux machines
            # « 00000000-… » se heurteraient sur l'index d'unicité du parc.
            Write-Err ("note : UUID matériel non renseigné (machine virtuelle ?). " +
                       "La machine sera identifiée par son seul système.")
        }
        $answer = Send-Json $Url "/symbifox/patch/v1/enrol" @{
            code         = $Code
            machine_id   = Get-MachineId
            machine_uuid = $uuid
            os_family    = "windows"
            os_release   = Get-OsRelease
            hostname     = $env:COMPUTERNAME
        } $null
        if (-not $answer.ok) {
            Write-Err "enrôlement refusé : $($answer.error)"
            return 1
        }
        Save-Conf ([ordered]@{ url = $Url; token = $answer.token; endpoint = $answer.endpoint })
        Say "système « $($answer.system) » enrôlé sur $($answer.name) ($($answer.endpoint))"
        return 0
    }

    $conf = Read-Conf
    if (-not $conf["url"] -or -not $conf["token"]) {
        Write-Err "pas de configuration : lancer d'abord « symbifox-hostd.ps1 enrol »"
        return 1
    }
    $conf = [pscustomobject]$conf

    if ($Command -eq "poll") { return (Invoke-Poll $conf) }

    $answer = Send-Json $conf.url "/symbifox/patch/v1/report" (Get-Collect) $conf.token
    if (-not $answer.ok) {
        Write-Err "relevé refusé : $($answer.error)"
        return 1
    }
    if ($answer.pending_known) {
        $compte = "{0} en attente ({1:+0;-0;0})" -f $answer.pending, [int]$answer.delta
    } else {
        $compte = "compte INCONNU (Windows Update ou winget n'a pas répondu)"
    }
    Say "relevé déposé : $compte, système $($answer.state)"
    return 0
}

exit (Main)
