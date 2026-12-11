#!/usr/bin/env bash
# Free check of the plan, remaining credit and expiry date (AWS Free Tier API, without Cost Explorer).
# Usage: AWS_PROFILE=rental bash deploy/aws/credits.sh
set -euo pipefail
aws freetier get-account-plan-state --region us-east-1 \
  --query '{Plan:accountPlanType,Status:accountPlanStatus,RemainingUSD:accountPlanRemainingCredits.amount,Expires:accountPlanExpirationDate}' \
  --output table
