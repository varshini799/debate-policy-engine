#!/usr/bin/env bash
# Tear down the stack:  ./destroy.sh      (asks to confirm)   ./destroy.sh -y   (no prompt)
# Deletes the DynamoDB table (all debates, records, audit logs), Lambdas, state machine, API, log groups,
# dashboard and alarms. Keeps the CDKToolkit bootstrap stack and SES identities.
set -euo pipefail
STACK=DebatePolicyEngineStack
REGION=us-east-1
YES=false
[ "${1:-}" = "-y" ] && YES=true
if ! aws cloudformation describe-stacks --region $REGION --stack-name $STACK >/dev/null 2>&1; then
  echo "Stack $STACK not found in $REGION. Nothing to delete."; exit 0
fi
ACCOUNT=$(aws sts get-caller-identity --query Account --output text)
echo "This will permanently delete $STACK in account $ACCOUNT ($REGION), including every stored debate."
if ! $YES; then
  read -r -p "Type 'delete' to continue: " ans
  [ "$ans" = "delete" ] || { echo "Cancelled."; exit 1; }
fi
aws cloudformation delete-stack --region $REGION --stack-name $STACK
aws cloudformation wait stack-delete-complete --region $REGION --stack-name $STACK
echo "Stack deleted."
