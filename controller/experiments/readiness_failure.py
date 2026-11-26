
import time
from datetime import datetime, timezone

from kubernetes.stream import stream

from controller.k8s import (
    get_deployment,
    get_pod_selector,
    get_ready_endpoint_count,
    get_ready_pods,
)


def pod_has_ready_endpoint(discovery, namespace, pod_ip, service_name):
    response = discovery.list_namespaced_endpoint_slice(
        namespace=namespace,
        label_selector=f"kubernetes.io/service-name={service_name}",
    )

    for endpoint_slice in response.items:
        for endpoint in endpoint_slice.endpoints or []:
            if (
                endpoint.addresses
                and pod_ip in endpoint.addresses
                and endpoint.conditions
                and endpoint.conditions.ready is True
            ):
                return True

    return False


def set_readiness(core, pod_name, namespace, container_name, action):
    path = (
        "/__lab/fail-readiness"
        if action == "fail"
        else "/__lab/restore-readiness"
    )

    return stream(
        core.connect_get_namespaced_pod_exec,
        pod_name,
        namespace,
        container=container_name,
        command=[
            "python",
            "-c",
            (
                "import urllib.request; "
                f"req = urllib.request.Request("
                f"'http://127.0.0.1:8000{path}', "
                "method='POST'); "
                "print(urllib.request.urlopen(req).read().decode())"
            ),
        ],
        stderr=True,
        stdin=False,
        stdout=True,
        tty=False,
    )


def wait_for_endpoint_state(
    discovery,
    namespace,
    service_name,
    pod_ip,
    expected,
    timeout,
):
    start = time.monotonic()

    while time.monotonic() - start < timeout:
        present = pod_has_ready_endpoint(
            discovery,
            namespace,
            pod_ip,
            service_name,
        )

        if present == expected:
            return time.monotonic() - start

        time.sleep(0.25)

    raise TimeoutError(
        f"Endpoint did not reach expected state: "
        f"ready={expected} within {timeout}s."
    )


def run_readiness_failure(
    core,
    apps,
    discovery,
    namespace="krlab",
    deployment_name="resilience-demo",
    service_name="resilience-demo",
    target_pod=None,
    container_name="api",
    timeout=60,
):
    deployment = get_deployment(
        apps,
        namespace,
        deployment_name,
    )

    desired = deployment.spec.replicas or 1
    selector = get_pod_selector(deployment)

    ready_pods = get_ready_pods(core, namespace, selector)
    endpoint_count = get_ready_endpoint_count(
        discovery,
        namespace,
        service_name,
    )

    if len(ready_pods) != desired or endpoint_count != desired:
        raise RuntimeError(
            f"Workload must be fully healthy before experiment. "
            f"Ready Pods: {len(ready_pods)}/{desired}; "
            f"endpoints: {endpoint_count}/{desired}."
        )

    if target_pod:
        pod = next(
            (
                item for item in ready_pods
                if item.metadata.name == target_pod
            ),
            None,
        )
        if pod is None:
            raise ValueError(f"Pod '{target_pod}' is not Ready.")
    else:
        pod = ready_pods[0]

    pod_name = pod.metadata.name
    pod_ip = pod.status.pod_ip

    if not pod_ip:
        raise RuntimeError(f"Pod '{pod_name}' has no IP address.")

    print("\n========== READINESS FAILURE EXPERIMENT ==========")
    print(f"Pod:               {pod_name}")
    print(f"Pod IP:            {pod_ip}")
    print(f"Initial endpoints: {endpoint_count}")
    print("==================================================\n")

    failure_injected = False
    failure_started = time.monotonic()
    failure_started_at = datetime.now(timezone.utc)

    try:
        print("[INJECT] Activating readiness failure...")

        set_readiness(
            core,
            pod_name,
            namespace,
            container_name,
            "fail",
        )
        failure_injected = True

        print("[MONITOR] Waiting for endpoint removal...")

        removal_seconds = wait_for_endpoint_state(
            discovery,
            namespace,
            service_name,
            pod_ip,
            expected=False,
            timeout=timeout,
        )

        removal_timestamp = datetime.now(timezone.utc)

        print(
            f"[OBSERVED] Endpoint removed after "
            f"{removal_seconds:.3f}s"
        )

    finally:
        if failure_injected:
            print("[RESTORE] Restoring readiness...")

            set_readiness(
                core,
                pod_name,
                namespace,
                container_name,
                "restore",
            )

    restoration_started = time.monotonic()
    restoration_timestamp = datetime.now(timezone.utc)

    print("[MONITOR] Waiting for endpoint restoration...")

    recovery_seconds = wait_for_endpoint_state(
        discovery,
        namespace,
        service_name,
        pod_ip,
        expected=True,
        timeout=timeout,
    )

    recovered_at = datetime.now(timezone.utc)

    final_endpoints = get_ready_endpoint_count(
        discovery,
        namespace,
        service_name,
    )

    result = {
        "experiment": "readiness-failure",
        "result": "recovered",
        "namespace": namespace,
        "pod": pod_name,
        "pod_ip": pod_ip,
        "failure_started_at": failure_started_at.isoformat(),
        "endpoint_removed_at": removal_timestamp.isoformat(),
        "restoration_started_at": restoration_timestamp.isoformat(),
        "recovered_at": recovered_at.isoformat(),
        "endpoint_removal_seconds": round(removal_seconds, 3),
        "endpoint_recovery_seconds": round(recovery_seconds, 3),
        "final_ready_endpoints": final_endpoints,
    }

    print("\n========== EXPERIMENT RESULT ==========")
    print(f"Endpoint removal:   {removal_seconds:.3f}s")
    print(f"Endpoint recovery:  {recovery_seconds:.3f}s")
    print(f"Final endpoints:    {final_endpoints}")
    print("Result:             RECOVERED")
    print("=======================================\n")

    return result
