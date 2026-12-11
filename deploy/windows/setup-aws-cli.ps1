# Installs AWS CLI v2 on Windows and prepares sign-in WITHOUT root access.
# IAM Identity Center / AWS Organizations is deliberately NOT used (it can end the Free Plan);
# a normal IAM user with "aws login" is used instead (short-lived credentials through the browser).
# Usage (PowerShell):  powershell -ExecutionPolicy Bypass -File deploy\windows\setup-aws-cli.ps1

$ErrorActionPreference = 'Stop'

if (-not (Get-Command aws -ErrorAction SilentlyContinue)) {
    Write-Host '==> Installing AWS CLI v2 (winget)'
    winget install --id Amazon.AWSCLI -e --accept-package-agreements --accept-source-agreements
    Write-Host 'Installation finished. Please reopen PowerShell and run the script again.'
    exit 0
}

aws --version

Write-Host @'

Sign in with your own IAM user (not root):
  1. AWS Console -> IAM -> Users -> Create user (allow console access).
  2. Permissions: the managed policy "SignInLocalDevelopmentAccess" and the policy from
     deploy\aws\iam-policy.json (IAM -> Policies -> Create policy -> paste the JSON).
  3. Sign in:  aws login --profile rental        (opens the browser, sign-in as the IAM user)
  4. Check:    aws sts get-caller-identity --profile rental
No permanent access keys are stored. Never use root credentials.
'@
