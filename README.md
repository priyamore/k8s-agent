# Kubernetes troubleshooting agent

A small Python agent that diagnoses a broken Kubernetes app. Claude picks which read-only kubectl command to run next. The script runs it and sends the output back. This repeats until Claude finds the root cause.

## Why I built it

I broke an nginx app on purpose with a bad readiness probe and debugged it by hand: get pods, describe, logs, endpoints. Then I gave an agent the same commands as tools to see if it would follow the same path.

## How it works

1. The ticket goes into a conversation list.
2. The script sends the conversation and the tool definitions to the Claude API.
3. Claude replies with either a tool request or a final diagnosis.
4. For a tool request, the script runs the matching kubectl command and appends the request and the output to the conversation.
5. Back to step 2. The loop stops at a diagnosis or after 15 calls.

Tools:

| Tool | Command |
|---|---|
| get_pods | kubectl get pods -o wide |
| describe_pod | kubectl describe pod |
| get_pod_logs | kubectl logs --tail=40 |
| get_events | kubectl events |
| get_service_endpoints | kubectl get service, kubectl get endpointslices |

## Safety

- Every tool is read-only. The agent can't change the cluster.
- kubectl runs from an argument list with no shell, so a pod name can't inject extra commands.
- Errors and timeouts go back to Claude as text, so it can correct itself.

## Run it

    pip install -r requirements.txt
    export ANTHROPIC_API_KEY=...
    python agent.py "The web deployment in default should have 3 pods but only 1 is running."

You need kubectl access to a cluster. I used the Killercoda Kubernetes playground.

## Example

Setup: a ResourceQuota that allows 1 pod, and a Deployment that asks for 3.

    kubectl create quota pod-limit --hard=pods=1
    kubectl create deployment web --image=nginx --replicas=3

Run (Shortened):

    [step 1] get_pods {'namespace': 'default'}
    [step 1] get_events {'namespace': 'default'}

    === DIAGNOSIS ===
    Cause: A ResourceQuota named pod-limit in the default namespace caps the
    namespace at 1 pod. The first web pod used up that allowance, so the API
    server rejects the other two.
    Evidence: The ReplicaSet logs FailedCreate: exceeded quota: pod-limit,
    requested: pods=1, used: pods=1, limited: pods=1.
    Fix: Raise the quota's pod limit (at least 4, to leave room for rolling updates).

## Next

- A tool to read ResourceQuotas and other objects directly
- Run it against the OpenTelemetry demo app with its built-in failure flags
- Compare its answers with HolmesGPT