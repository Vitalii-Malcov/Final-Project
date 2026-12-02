# Installiert die AWS CLI v2 unter Windows und bereitet die Anmeldung OHNE Root-Zugang
# und OHNE dauerhafte Access Keys vor (IAM Identity Center / SSO).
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

Anmeldung (empfohlen: IAM Identity Center, temporäre Zugangsdaten, kein Root):
  1. In der AWS Console: IAM Identity Center aktivieren, einen Benutzer anlegen und ihm ein
     Berechtigungsset zuweisen (z. B. PowerUserAccess, ohne IAM-Verwaltung).
  2. Danach:   aws configure sso --profile rental
  3. Anmelden: aws sso login --profile rental
  4. Prüfen:   aws sts get-caller-identity --profile rental
Alternative: ein IAM-Benutzer (nicht Root!) mit eingeschränkten Rechten und eigenem Access Key:
  aws configure --profile rental
Niemals Root-Access-Keys erzeugen und keine Schlüssel in Git oder in den Chat kopieren.
'@
