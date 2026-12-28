# Findings, with the commands

Tested 28 December 2026 on EKS 1.34 in `us-west-2`. Add-on `v8.0.1-eksbuild.1`, Collector contrib `v0.167.0`.
The same Bedrock app ran on two paths: Path A (the CloudWatch Observability add-on) and Path B (my own Collector).
This page holds the details that don't fit in the blog post. Queries are in [queries.md](queries.md).

## 1. Traces need Transaction Search first

With the add-on installed and an app sending traces, nothing showed up in X-Ray. The agent log said:

```
The OTLP API is supported with CloudWatch Logs as a Trace Segment Destination.
Please enable the CloudWatch Logs destination for your traces using the
UpdateTraceSegmentDestination API
```

The AWS docs list this as a prerequisite on the OTLP ingestion page: Transaction Search must be on in the account and Region.

Two steps (the full policy is in `scripts/run.sh`):

```bash
aws logs put-resource-policy \
  --policy-name TransactionSearchXRayAccess \
  --policy-document file://xray-policy.json

aws xray update-trace-segment-destination --destination CloudWatchLogs
```

- The destination status stays `PENDING` for several minutes. While it is pending, the agent drops spans and they don't come back.
- Skipping the resource policy gives an `AccessDeniedException` on the second command.
- Spans end up in the `aws/spans` log group.

## 2. Prometheus scraping was off by default

The AWS docs say scraping of `ServiceMonitor` and `PodMonitor` objects is on by default from add-on 8.0.0. On two fresh clusters on two different days, with no configuration values:

- No cluster-scraper pods and no target-allocator pods ran.
- The `monitoring.coreos.com` CRDs did not exist.
- `aws eks describe-addon-configuration` showed `otelPrometheusMonitor.enabled` with `"default": false`.

After switching it on, the scraper pods started and the add-on's operator created both CRDs:

```bash
aws eks update-addon \
  --cluster-name my-cluster \
  --addon-name amazon-cloudwatch-observability \
  --resolve-conflicts OVERWRITE \
  --configuration-values '{"otelPrometheusMonitor":{"enabled":true}}'
```

Tracked in [aws-observability/helm-charts#462](https://github.com/aws-observability/helm-charts/issues/462).

## 3. Prometheus counters through my own Collector

The Collector's `prometheus` receiver scraped the app. The same data went through two pipelines: one raw, one with the `metricstarttime` processor in front.

The raw pipeline logged, over and over:

```
Partial success response ... StartTimeUnixNano is required for metric
'process_cpu_seconds_total' (cumulative datapoints must carry a start time;
metrics scraped from Prometheus endpoints do not provide one)
```

| Counter | Add-on | Collector, raw | Collector, with `metricstarttime` |
|---|---|---|---|
| `demo_questions_prom_total` | Arrived | Arrived | Arrived |
| `process_cpu_seconds_total` | Arrived | **Missing** | Arrived |
| `python_gc_collections_total` | Arrived | **Missing** | Arrived |

The counter that survived has a `_created` series. The two that went missing don't. That is an observation. I did not confirm that `_created` is how the receiver finds a start time.

The fix:

```yaml
processors:
  metricstarttime:
    strategy: true_reset_point
```

Notes:

- The processor's README spells it `metric_start_time` now. `metricstarttime` worked on `v0.167.0`.
- Only the default strategy was tried. The README lists two others: `subtract_initial_point` and `start_time_metric`.
- The README warns that many backends reject the first point of `true_reset_point` (equal start and end time), and that if it is rejected, the next point looks like a very large rate. Rates over time were not checked.
- The OTLP data model treats the start time as optional but strongly recommended for sums and histograms. A server that rejects part of a request must answer with a partial success. The client must not retry.

## 4. Kubernetes context

On Path A, the Bedrock span carried `aws.local.environment = aws_eks:<cluster>/demo-a`. On Path B it said `generic:default`. A Collector can add Kubernetes attributes with the `k8sattributes` processor.

## 5. Logs and traces link up

The app writes one log line inside each span. The lines arrive in `/aws/cwagent/<cluster>/otlp` with `traceId` and `spanId`. In one run, 3 of 7 recent log lines joined to spans. The 4 oldest were written during the first minute after start-up, while the trace destination was still switching. That timing matches the dropped spans in section 1. The cause was not proven.

## 6. GenAI spans

With `OTEL_SEMCONV_STABILITY_OPT_IN=gen_ai_latest_experimental`, `opentelemetry-instrumentation-botocore` produced a child span for each Converse call, on both paths, with attributes such as `gen_ai.request.model`, `gen_ai.usage.input_tokens`, `gen_ai.usage.output_tokens` and `gen_ai.response.finish_reasons`. CloudWatch added `aws.*` attributes such as `aws.genai.span_kind`.

## 7. PromQL alarm

An alarm on the SDK counter went from `OK` to `ALARM` in about 100 seconds. See [queries.md](queries.md) for the code. AWS CLI v2.32 did not know `--evaluation-criteria`. A current SDK did.

## What was not tested

Scale, dashboards, retention, many accounts, cost, redaction and sampling, the exit path through Logs subscription filters, and the re:Invent features (profiles, Omni, bearer tokens for traces).
