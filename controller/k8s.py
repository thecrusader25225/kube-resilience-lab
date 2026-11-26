
from kubernetes import client, config


def get_clients():
    """
    Load the current kubeconfig context and initialize
    the Kubernetes API clients.
    """
    config.load_kube_config()

    return {
        "core": client.CoreV1Api(),
        "apps": client.AppsV1Api(),
        "discovery": client.DiscoveryV1Api(),
    }


def get_deployment(apps, namespace, deployment_name):
    return apps.read_namespaced_deployment(
        name=deployment_name,
        namespace=namespace,
    )


def get_pod_selector(deployment):
    labels = deployment.spec.selector.match_labels

    return ",".join(
        f"{key}={value}"
        for key, value in labels.items()
    )


def list_pods(core, namespace, selector):
    response = core.list_namespaced_pod(
        namespace=namespace,
        label_selector=selector,
    )

    return response.items


def is_pod_ready(pod):
    if pod.metadata.deletion_timestamp is not None:
        return False

    if pod.status.phase != "Running":
        return False

    conditions = pod.status.conditions or []

    return any(
        condition.type == "Ready"
        and condition.status == "True"
        for condition in conditions
    )


def get_ready_pods(core, namespace, selector):
    pods = list_pods(core, namespace, selector)

    return [
        pod for pod in pods
        if is_pod_ready(pod)
    ]


def get_ready_endpoint_count(discovery, namespace, service_name):
    response = discovery.list_namespaced_endpoint_slice(
        namespace=namespace,
        label_selector=f"kubernetes.io/service-name={service_name}",
    )

    count = 0

    for endpoint_slice in response.items:
        for endpoint in endpoint_slice.endpoints or []:
            conditions = endpoint.conditions

            # A missing ready condition is treated as ready.
            if conditions is None or conditions.ready is not False:
                if endpoint.addresses:
                    count += 1

    return count
