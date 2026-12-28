#!/usr/bin/env bash
# Deletes the cluster and undoes the account-level settings made by run.sh.
set -euo pipefail

CLUSTER=${CLUSTER:-otel-cw-demo}
REGION=${REGION:-us-west-2}

# Policies attached by run.sh sit outside the CloudFormation stack, so remove them
# first. Otherwise they can block the deletion of the node role.
ROLE_ARN=$(aws eks describe-nodegroup --cluster-name "$CLUSTER" --nodegroup-name ng \
  --region "$REGION" --query nodegroup.nodeRole --output text 2>/dev/null || true)
if [ -n "${ROLE_ARN:-}" ] && [ "$ROLE_ARN" != "None" ]; then
  ROLE=${ROLE_ARN##*/}
  aws iam delete-role-policy --role-name "$ROLE" --policy-name otel-test-bedrock || true
  aws iam detach-role-policy --role-name "$ROLE" --policy-arn arn:aws:iam::aws:policy/CloudWatchAgentServerPolicy || true
  aws iam detach-role-policy --role-name "$ROLE" --policy-arn arn:aws:iam::aws:policy/AWSXrayWriteOnlyAccess || true
fi

eksctl delete cluster --name "$CLUSTER" --region "$REGION" --wait
aws xray update-trace-segment-destination --destination XRay --region "$REGION"
aws logs delete-resource-policy --policy-name TransactionSearchXRayAccess --region "$REGION"
for g in $(aws logs describe-log-groups --region "$REGION" \
    --query "logGroups[?contains(logGroupName, '${CLUSTER}')].logGroupName" --output text); do
  aws logs delete-log-group --log-group-name "$g" --region "$REGION"
done
# Spans are stored in this group once Transaction Search is on.
aws logs delete-log-group --log-group-name aws/spans --region "$REGION" || true
echo "Cleaned up."
