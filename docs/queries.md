# Queries and checks

## PromQL in CloudWatch

CloudWatch keeps OpenTelemetry names as they are. A metric with a dot in its name needs quotes. Resource attributes become labels that start with `@resource.`.

```promql
sum({"demo.questions", "@resource.service.name"="bedrock-demo-a"})
```

Check that each Prometheus counter you care about arrived. Ask for the exact names:

```promql
demo_questions_prom_total
process_cpu_seconds_total
python_gc_collections_total
```

The histogram is native, so there is no `_count` or `_bucket` series. Use:

```promql
histogram_avg({"demo.answer.duration", "@resource.service.name"="bedrock-demo-a"})
```

`scripts/query.sh` runs a set of these. The request must be signed with SigV4. The endpoint is `https://monitoring.<region>.amazonaws.com/api/v1/query`.

## Find the slowest model call (Logs Insights on `aws/spans`)

Write the attribute names with their dots unquoted. Quoted names gave a syntax error.

```
fields name, traceId, durationNano/1000000 as ms,
       attributes.gen_ai.usage.input_tokens as in_tokens,
       attributes.gen_ai.usage.output_tokens as out_tokens
| filter name like /chat/
| sort ms desc
| limit 5
```

## Join a log line to its spans

Take a `traceId` from a log line in `/aws/cwagent/<cluster>/otlp`, then search the spans:

```bash
aws logs filter-log-events \
  --log-group-name aws/spans \
  --filter-pattern '"<traceId>"'
```

## PromQL alarm (needs a current SDK)

```python
import boto3

cw = boto3.client("cloudwatch", region_name="us-west-2")
cw.put_metric_alarm(
    AlarmName="otel-cw-demo-questions",
    EvaluationCriteria={"PromQLCriteria": {
        "Query": 'sum({"demo.questions", "@resource.service.name"="bedrock-demo-a"}) > 5',
        "PendingPeriod": 0,
        "RecoveryPeriod": 0,
    }},
    EvaluationInterval=60,
)
```

## Check that nothing is dropped

Not all of this was run. Treat it as a starting point.

1. List the metric names you expect and query each one.
2. Emit a known counter at a fixed rate from one app (a canary). Compare what you sent with what arrived.
3. Search the Collector logs for `Partial success`.
4. Run both paths side by side for a day and compare counts.
