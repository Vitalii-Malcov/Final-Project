# Installiert die AWS CLI v2 unter Windows und bereitet die Anmeldung OHNE Root-Zugang vor.
# Es wird bewusst KEIN IAM Identity Center / AWS Organizations verwendet (kann den Free Plan
# beenden), sondern ein normaler IAM-Benutzer mit "aws login" (kurzlebige Zugangsdaten per Browser).
# Aufruf (PowerShell):  powershell -ExecutionPolicy Bypass -File deploy\windows\setup-aws-cli.ps1

$ErrorActionPreference = 'Stop'

if (-not (Get-Command aws -ErrorAction SilentlyContinue)) {
    Write-Host '==> Installiere AWS CLI v2 (winget)'
    winget install --id Amazon.AWSCLI -e --accept-package-agreements --accept-source-agreements
    Write-Host 'Installation beendet. PowerShell bitte neu öffnen und das Skript erneut starten.'
    exit 0
}

aws --version

Write-Host @'

Anmeldung mit einem eigenen IAM-Benutzer (nicht Root):
  1. AWS Console -> IAM -> Users -> Create user (Konsolenzugriff erlauben).
  2. Berechtigungen: die verwaltete Richtlinie "SignInLocalDevelopmentAccess" und die Richtlinie aus
     deploy\aws\iam-policy.json (IAM -> Policies -> Create policy -> JSON einfügen).
  3. Anmelden:  aws login --profile rental        (öffnet den Browser, Anmeldung als IAM-Benutzer)
  4. Prüfen:    aws sts get-caller-identity --profile rental
Es werden keine dauerhaften Access Keys gespeichert. Root-Zugangsdaten niemals verwenden.
'@
