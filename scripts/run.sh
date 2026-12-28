#!/usr/bin/env bash
# Creates the cluster, installs the add-on and deploys both paths.
# Costs money until cleanup.sh runs.
set -euo pipefail
cd "$(dirname "$0")/.."

CLUSTER=${CLUSTER:-otel-cw-demo}
REGION=${REGION:-us-west-2}
ACCOUNT=$(aws sts get-caller-identity --query Account --output text)

eksctl create cluster --name "$CLUSTER" --region "$REGION" --nodegroup-name ng \
  --node-type t3.medium --nodes 2 --managed --tags purpose=otel-test

ROLE_ARN=$(aws eks describe-nodegroup --cluster-name "$CLUSTER" --nodegroup-name ng \
  --region "$REGION" --query nodegroup.nodeRole --output text)
ROLE=${ROLE_ARN##*/}
aws iam attach-role-policy --role-name "$ROLE" --policy-arn arn:aws:iam::aws:policy/CloudWatchAgentServerPolicy
aws iam attach-role-policy --role-name "$ROLE" --policy-arn arn:aws:iam::aws:policy/AWSXrayWriteOnlyAccess
aws iam put-role-policy --role-name "$ROLE" --policy-name otel-test-bedrock --policy-document "{
  \"Version\":\"2012-10-17\",\"Statement\":[{\"Effect\":\"Allow\",
  \"Action\":[\"bedrock:InvokeModel\",\"bedrock:Converse\"],
  \"Resource\":[\"arn:aws:bedrock:*::foundation-model/*\",\"arn:aws:bedrock:*:${ACCOUNT}:inference-profile/*\"]}]}"

# Traces need Transaction Search (trace segment destination = CloudWatch Logs).
aws logs put-resource-policy --policy-name TransactionSearchXRayAccess --region "$REGION" --policy-document "{
  \"Version\":\"2012-10-17\",\"Statement\":[{\"Sid\":\"TransactionSearchXRayAccess\",\"Effect\":\"Allow\",
  \"Principal\":{\"Service\":\"xray.amazonaws.com\"},\"Action\":\"logs:PutLogEvents\",
  \"Resource\":[\"arn:aws:logs:${REGION}:${ACCOUNT}:log-group:aws/spans:*\",\"arn:aws:logs:${REGION}:${ACCOUNT}:log-group:/aws/application-signals/data:*\"],
  \"Condition\":{\"ArnLike\":{\"aws:SourceArn\":\"arn:aws:xray:${REGION}:${ACCOUNT}:*\"},\"StringEquals\":{\"aws:SourceAccount\":\"${ACCOUNT}\"}}}]}"
aws xray update-trace-segment-destination --destination CloudWatchLogs --region "$REGION"

# The add-on, with Prometheus scraping turned on (it is off by default in v8.0.1).
aws eks create-addon --cluster-name "$CLUSTER" --addon-name amazon-cloudwatch-observability \
  --addon-version v8.0.1-eksbuild.1 --region "$REGION" \
  --configuration-values '{"otelPrometheusMonitor":{"enabled":true}}'
aws eks wait addon-active --cluster-name "$CLUSTER" --addon-name amazon-cloudwatch-observability --region "$REGION"

# Path A
kubectl apply -f k8s/path-a-addon/app.yaml
kubectl -n demo-a create configmap app-code --from-file=app.py=app/app.py
until kubectl get crd podmonitors.monitoring.coreos.com >/dev/null 2>&1; do sleep 5; done
kubectl apply -f k8s/path-a-addon/podmonitor.yaml

# Path B
kubectl apply -f k8s/path-b-collector/collector.yaml
kubectl -n demo-b create configmap app-code --from-file=app.py=app/app.py
kubectl apply -f k8s/path-b-collector/app.yaml

echo "Done. Wait about 3 minutes, then run ./scripts/query.sh"
