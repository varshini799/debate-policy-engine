#!/usr/bin/env bash
# One-command deploy:   ./deploy.sh sender@example.com
#
# Same as `cdk deploy -c sender_email=...`, but deploys the synthesized template with the AWS CLI,
# because on some networks the cdk CLI's own HTTP client times out. The sender (and, while SES is in
# sandbox mode, every recipient) must be a verified SES identity.
#   FAULTS=false ./deploy.sh ...   disables the fault-injection checkboxes
set -euo pipefail
cd "$(dirname "$0")"
SENDER="${1:?usage: ./deploy.sh sender@example.com}"
STACK=DebatePolicyEngineStack
REGION=us-east-1
export JSII_RUNTIME_PACKAGE_CACHE=disabled
[ -d .venv ] || { python3 -m venv .venv && .venv/bin/pip install -q -r requirements.txt; }
. .venv/bin/activate
ACCOUNT=$(aws sts get-caller-identity --query Account --output text)
BUCKET="cdk-hnb659fds-assets-${ACCOUNT}-${REGION}"
aws s3api head-bucket --bucket "$BUCKET" 2>/dev/null || {
  echo "CDK bootstrap bucket missing: run  npx aws-cdk@latest bootstrap aws://$ACCOUNT/$REGION"; exit 1; }

rm -rf cdk.out        # stale synth output would fail the template-drift test
python -m pytest -q   # never deploy a build that fails its own invariant tests

npx --yes aws-cdk@latest synth -q -c sender_email="$SENDER" -c faults="${FAULTS:-true}" >/dev/null
python -m pytest -q tests/test_round_cap.py -k synthesized_definition   # deployed state machine == workflow.py

TMP=$(mktemp -d)
python - "$STACK" <<'PY' | while read -r src packaging key; do
import json, sys
a = json.load(open(f"cdk.out/{sys.argv[1]}.assets.json"))
for v in a["files"].values():
    key = list(v["destinations"].values())[0]["objectKey"]
    print(v["source"]["path"], v["source"]["packaging"], key)
PY
  if [ "$packaging" = "zip" ]; then
    (cd "cdk.out/$src" && zip -qr "$TMP/$key" .)
    aws s3 cp --quiet "$TMP/$key" "s3://$BUCKET/$key" --region $REGION
  else
    aws s3 cp --quiet "cdk.out/$src" "s3://$BUCKET/$key" --region $REGION
  fi
done
rm -rf "$TMP"

aws cloudformation deploy --region $REGION --stack-name $STACK \
  --template-file cdk.out/$STACK.template.json \
  --s3-bucket "$BUCKET" --capabilities CAPABILITY_IAM CAPABILITY_NAMED_IAM --no-fail-on-empty-changeset

aws cloudformation describe-stacks --region $REGION --stack-name $STACK \
  --query 'Stacks[0].Outputs' --output table
