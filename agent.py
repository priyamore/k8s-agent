# Diagnoses a broken Kubernetes app by letting Claude run read-only kubectl commands.
import subprocess
import sys

import anthropic

MODEL = "claude-opus-5-6"
MAX_STEPS = 15  # caps API calls so a confused run can't loop (and spend) forever

SYSTEM_PROMPT = (
    "You are an on-call engineer diagnosing a Kubernetes problem. "
    "Use the tools to investigate, one step at a time. You can only read, never change anything. "
    "When you know the root cause, answer with: the cause, the evidence you saw, and the exact fix."
)

# Every tool is read-only, so the agent can't change the cluster.
TOOLS = [
    {
        "name": "get_pods",
        "description": "List pods with status, ready count, restarts and node (kubectl get pods -o wide).",
        "input_schema": {
            "type": "object",
            "properties": {"namespace": {"type": "string", "description": "Namespace, e.g. default"}},
            "required": ["namespace"],
        },
    },
    {
        "name": "describe_pod",
        "description": "Show a pod's details, probes, conditions and recent events (kubectl describe pod).",
        "input_schema": {
            "type": "object",
            "properties": {
                "pod_name": {"type": "string"},
                "namespace": {"type": "string"},
            },
            "required": ["pod_name", "namespace"],
        },
    },
    {
        "name": "describe_resourcequota",
        "description": "Show resource quota for the given namespace to check for the used, hard CPU, memory, pods allocated quota.",
        "input_schema": {
            "type": "object",
            "properties": {
                "namespace": {"type": "string"},
            },
            "required": ["namespace"],
        },
    },
    {
        "name": "get_pod_logs",
        "description": "Show the last 40 log lines of a pod's container (kubectl logs --tail=40).",
        "input_schema": {
            "type": "object",
            "properties": {
                "pod_name": {"type": "string"},
                "namespace": {"type": "string"},
            },
            "required": ["pod_name", "namespace"],
        },
    },
    {
        "name": "get_events",
        "description": "Show recent events for all objects in the given namespace (pods, ReplicaSets, Deployments). Use it for an overview of what's failing, especially when the problem isn't tied to one pod (kubectl events).",
        "input_schema": {
            "type": "object",
            "properties": {
                "namespace": {"type": "string"},
            },
            "required": ["namespace"],
        },
    },
    {
        "name": "get_service_endpoints",
        "description": "Show a Service and the ready pod IPs behind it (kubectl get service and endpointslices).",
        "input_schema": {
            "type": "object",
            "properties": {
                "service_name": {"type": "string"},
                "namespace": {"type": "string"},
            },
            "required": ["service_name", "namespace"],
        },
    },
]


def run_kubectl(arguments):
    """Run kubectl and return its output as text."""
    # Arguments go in as a list with no shell, so a pod name can't inject extra commands.
    try:
        finished = subprocess.run(["kubectl"] + arguments, capture_output=True, text=True, timeout=30)
        output = finished.stdout + finished.stderr
        return output.strip() or "(no output)"
    except subprocess.TimeoutExpired as error:
        return "timeout error " + str(error)


def run_tool(tool_name, tool_input):
    namespace = tool_input.get("namespace", "default")
    if tool_name == "get_pods":
        return run_kubectl(["get", "pods", "-n", namespace, "-o", "wide"])
    if tool_name == "describe_pod":
        return run_kubectl(["describe", "pod", tool_input["pod_name"], "-n", namespace])
    if tool_name == "get_pod_logs":
        return run_kubectl(["logs", tool_input["pod_name"], "-n", namespace, "--tail=40"])
    if tool_name == "get_events":
        return run_kubectl(["events", "-n", namespace])
    if tool_name == "describe_resourcequota":
        return run_kubectl(["describe", "resourcequota", "-n", namespace])
    if tool_name == "get_service_endpoints":
        service_name = tool_input["service_name"]
        service_output = run_kubectl(["get", "service", service_name, "-n", namespace, "-o", "wide"])
        slices_output = run_kubectl(
            ["get", "endpointslices", "-n", namespace, "-l", "kubernetes.io/service-name=" + service_name]
        )
        return service_output + "\n\n" + slices_output
    return "Unknown tool: " + tool_name


def main():
    ticket = " ".join(sys.argv[1:]) or "The shop page doesn't load. The app is called shop, in namespace default."
    print("TICKET:", ticket, "\n")

    client = anthropic.Anthropic()  # reads ANTHROPIC_API_KEY from the environment
    conversation = [{"role": "user", "content": ticket}]  # full history, resent on every call

    for step_number in range(1, MAX_STEPS + 1):
        response = client.beta.messages.create(
            model=MODEL,
            max_tokens=16000,
            system=SYSTEM_PROMPT,
            tools=TOOLS,
            messages=conversation,
            output_config={"effort": "medium"},
            betas=["server-side-fallback-2026-07-01"],
            fallbacks="default",  # if this model declines, the API retries on another model
        )

        if response.stop_reason == "end_turn":
            for block in response.content:
                if block.type == "text":
                    print("\n=== DIAGNOSIS ===\n" + block.text)
            return

        if response.stop_reason != "tool_use":
            print("Stopped early:", response.stop_reason)
            return

        conversation.append({"role": "assistant", "content": response.content})

        tool_results = []
        for block in response.content:
            if block.type == "tool_use":
                print(f"[step {step_number}] {block.name} {block.input}")
                output = run_tool(block.name, block.input)
                tool_results.append({"type": "tool_result", "tool_use_id": block.id, "content": output})

        conversation.append({"role": "user", "content": tool_results})

    print(f"Gave up after {MAX_STEPS} steps without a diagnosis.")


if __name__ == "__main__":
    main()