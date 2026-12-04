#!/usr/bin/env bash
# Kostenlose Kontrolle von Plan, Restguthaben und Ablaufdatum (AWS Free Tier API, ohne Cost Explorer).
# Aufruf: AWS_PROFILE=rental bash deploy/aws/credits.sh
set -euo pipefail
aws freetier get-account-plan-state --region us-east-1 \
  --query '{Plan:accountPlanType,Status:accountPlanStatus,RemainingUSD:accountPlanRemainingCredits.amount,Expires:accountPlanExpirationDate}' \
  --output table
