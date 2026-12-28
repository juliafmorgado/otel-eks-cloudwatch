# Two ways to send OpenTelemetry from EKS to CloudWatch

A small app on Amazon EKS asks an Amazon Bedrock model a question every 15 seconds.
It produces traces (with GenAI semantic conventions), OTLP metrics and a Prometheus counter.
The same app runs twice, once per path, and we compare what arrives in CloudWatch.

| | Path A: add-on | Path B: your own Collector |
|---|---|---|
| What runs | The CloudWatch Observability EKS add-on (v8.0.1) | `opentelemetry-collector-contrib` v0.167.0 |
| Prometheus scraping | `PodMonitor` read by the add-on's agent | `prometheus` receiver |
| Sending | The agent, no config from you | `otlphttp` exporters with `sigv4auth` |
| Manifests | `k8s/path-a-addon/` | `k8s/path-b-collector/` |

More detail: [docs/findings.md](docs/findings.md) has every finding with its commands, and [docs/queries.md](docs/queries.md) has the PromQL and Logs Insights queries.

Tested on EKS 1.34, `us-west-2`, December 2026. Everything below was run, not read from docs.

## Results

| Check | Path A (add-on) | Path B (Collector) |
|---|---|---|
| Traces with `gen_ai.*` attributes from the Bedrock call | Yes | Yes |
| Kubernetes attributes added to spans (for example `aws.local.environment = aws_eks:<cluster>/demo-a`) | Yes | No (`generic:default`), unless you add a `k8sattributes` processor |
| OTLP metrics from the SDK (`demo.questions`, `demo.answer.duration`) | Yes | Yes |
| Prometheus counter `demo_questions_prom_total` (has a `_created` series) | Yes | Yes |
| Prometheus counters without a `_created` series (`process_cpu_seconds_total`, `python_gc_collections_total`) | Yes | **Dropped** unless the `metricstarttime` processor is in the pipeline |

### The Prometheus counter drop (Path B)

CloudWatch's OTLP metrics endpoint answers a partial success. The Collector logs:

```
StartTimeUnixNano is required for metric 'process_cpu_seconds_total' ... (cumulative datapoints must
carry a start time; metrics scraped from Prometheus endpoints do not provide one)
```

With the `metricstarttime` processor (`strategy: true_reset_point`) the same counters arrive.
The `variant` resource attribute in `k8s/path-b-collector/collector.yaml` separates the two pipelines (`raw` and `fixed`).
In this test, the raw pipeline only delivered the counter that came with a `_created` series.

## Can CloudWatch be your OpenTelemetry backend? Five checks

Run on the add-on path (Path A) unless noted. `us-west-2`, 28 December 2026.

| Check | What we did | Result |
|---|---|---|
| **Metrics** | Queried the SDK counter and histogram with PromQL. Created a PromQL alarm: `sum({"demo.questions", "@resource.service.name"="bedrock-demo-a"}) > 5`. | Queries work. The alarm moved from `OK` to `ALARM` ("1 time series evaluated to ALARM") within about 100 seconds. |
| **Traces** | Used Logs Insights on the `aws/spans` log group to find the slowest Bedrock call. | Worked. The slowest `chat us.amazon.nova-micro-v1:0` span took about 747 ms. Token counts are queryable as `attributes.gen_ai.usage.input_tokens`. |
| **Logs to traces** | The app logs a line inside each span. We took recent log lines and searched the spans for the same `traceId`. | The log lines carry `traceId` and `spanId`. 3 of 7 lines joined to spans. The 4 oldest did not: the agent logged trace errors only in the first minute after start-up, while the trace destination was still switching. We did not prove this is the cause. |
| **Names kept** | Compared what the app sent with what PromQL returned. | Kept: metric names with dots (`demo.questions`), units (`s`, `1`), types (Sum, Histogram), data point attributes (`outcome`), `service.name` (as `@resource.service.name`), and the `gen_ai.*` span attributes. |
| **Cost** | Not measured. The AWS bill lags by a day. | Open. |

Two things that work differently from Prometheus:
- The histogram is native. There is no `_count` or `_bucket` series. Use `histogram_avg(...)` and similar functions.
- The AWS CLI v2.32 used here did not know `--evaluation-criteria`, so `put-metric-alarm` failed. A current SDK (boto3) worked.

What we did **not** test: dashboards, retention, many accounts, load, sampling, or the cost. So this does not show that CloudWatch can replace a dedicated backend. It shows that these five things work.

### Things that surprised us

1. **Traces need Transaction Search.** Until the trace segment destination is `CloudWatchLogs`, the add-on's agent drops every span with an HTTP 400. This is listed as a prerequisite in the AWS docs. See "Setup" for the two commands.
2. **Prometheus scraping is off by default in add-on v8.0.1.** The AWS docs page for ServiceMonitor and PodMonitor says scraping is on by default. The add-on's configuration schema says `otelPrometheusMonitor.enabled` defaults to `false`, and on a fresh install no scraper pods and no `PodMonitor` CRDs exist. After you set it to `true`, the agent operator creates the CRDs itself.

## Run it

Prerequisites: `eksctl`, `kubectl`, `aws` (signed in), Bedrock access to `us.amazon.nova-micro-v1:0` in `us-west-2`.
This costs money while it runs (EKS control plane about $0.10 per hour plus two `t3.medium` nodes). Run the cleanup when you finish.

```bash
./scripts/run.sh      # creates the cluster, installs the add-on, deploys both paths
./scripts/query.sh    # asks CloudWatch PromQL what arrived
./scripts/cleanup.sh  # deletes the cluster and the account-level settings
```

## Setup details

Node role permissions used by the test (kept as small as the test allows):
`CloudWatchAgentServerPolicy`, `AWSXrayWriteOnlyAccess`, and an inline policy for `bedrock:InvokeModel` and `bedrock:Converse`.
The Collector in Path B uses `hostNetwork: true` so it can reach the instance metadata service for the node role credentials.

## Status and last tested

| | |
|---|---|
| Last tested | 28 December 2026 |
| EKS | 1.34, `us-west-2` |
| CloudWatch Observability add-on | `v8.0.1-eksbuild.1` |
| OpenTelemetry Collector (contrib) | `v0.167.0` |
| Python OpenTelemetry SDK | 1.46.x |

Things that may change, and what to check:

- **Prometheus scraping default.** In add-on `v8.0.1` it was off, although the docs say on. Tracked in [aws-observability/helm-charts#462](https://github.com/aws-observability/helm-charts/issues/462). If a newer version turns it on, you can drop `otelPrometheusMonitor` from `run.sh`.
- **Dropped counters on Path B.** This depends on how the CloudWatch OTLP endpoint treats metrics without a start time. Run `./scripts/run.sh` and `./scripts/query.sh`. If `process_cpu_seconds_total` now shows up for the raw pipeline too, the behaviour changed.
- **Collector names.** The Collector `v0.167.0` warned that `otlphttp` is a deprecated alias for `otlp_http` and that the `batch` processor is deprecated. Both still worked. Newer versions may remove them.
- **AWS CLI.** `put-metric-alarm` with PromQL needs a recent CLI or SDK.

If your results differ, please open an issue with the add-on and Collector versions.

## Limits of this test

- One app, one region, one Kubernetes version, two runs. `run.sh` ran start to finish once, and `cleanup.sh` ran once.
- The counter result is for a Collector sending straight to the CloudWatch OTLP endpoint. It is not a verdict on the add-on.
- Costs were not measured.
- The app image is a stock Python image that installs packages at start. For anything real, build your own image.
