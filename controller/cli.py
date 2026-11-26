
import argparse
import json
import time

from kubernetes import watch
from kubernetes.client.exceptions import ApiException
from controller.history import get_experiment_stats
from controller.k8s import (
    get_clients,
    get_deployment,
    get_pod_selector,
    get_ready_endpoint_count,
    get_ready_pods,
)

from controller.experiments.pod_delete import run_pod_deletion
from controller.experiments.container_crash import run_container_crash
from controller.experiments.readiness_failure import run_readiness_failure
from controller.experiments.node_drain import run_node_drain
from controller.metrics import publish_experiment_result

from controller.history import (
    get_experiment_history,
    save_experiment_result,
    save_failed_experiment,
)

def show_status(core, apps, discovery, namespace, deployment_name, service_name):
    deployment = get_deployment(
        apps,
        namespace,
        deployment_name,
    )

    selector = get_pod_selector(deployment)
    pods = get_ready_pods(core, namespace, selector)

    endpoints = get_ready_endpoint_count(
        discovery,
        namespace,
        service_name,
    )

    desired = deployment.spec.replicas or 1

    print(f"\nNamespace: {namespace}")
    print(f"Deployment: {deployment_name}")
    print(f"Desired replicas: {desired}")
    print(f"Ready Pods: {len(pods)}/{desired}")
    print(f"Ready endpoints: {endpoints}/{desired}\n")

    for pod in pods:
        print(
            f"{pod.metadata.name:45} "
            f"{pod.status.phase:10} "
            f"{pod.spec.node_name}"
        )


def watch_events(core, namespace):
    print(f"Watching Kubernetes events in namespace '{namespace}'...")
    print("Press Ctrl+C to stop.\n")

    while True:
        watcher = watch.Watch()

        try:
            for event in watcher.stream(
                core.list_namespaced_event,
                namespace=namespace,
                timeout_seconds=30,
            ):
                event_type = event["type"]
                obj = event["object"]

                timestamp = (
                    obj.event_time
                    or obj.last_timestamp
                    or obj.metadata.creation_timestamp
                )

                involved = obj.involved_object

                print(
                    f"[{timestamp}] "
                    f"{event_type} "
                    f"{obj.type or 'UNKNOWN'} "
                    f"{obj.reason or 'Unknown'} "
                    f"{involved.kind}/{involved.name}: "
                    f"{obj.message or ''}"
                )

        except KeyboardInterrupt:
            print("\nStopped event watcher.")
            return

        except ApiException as exc:
            print(f"Kubernetes API error: {exc}")
            time.sleep(2)

        finally:
            watcher.stop()


def record_failure(args, exc):
    experiment_names = {
        "delete-pod": "pod-deletion",
        "crash-container": "container-crash",
        "readiness-failure": "readiness-failure",
        "drain-node": "node-drain",
    }

    experiment = experiment_names.get(args.command)

    if experiment is None:
        return

    try:
        save_failed_experiment(
            experiment=experiment,
            namespace=args.namespace,
            error=exc,
        )
    except Exception as history_error:
        print(
            f"[WARNING] Could not save failed experiment: "
            f"{history_error}"
        )

def show_history(experiment=None, namespace=None, limit=20):
    if limit < 1:
        raise ValueError("History limit must be at least 1.")

    records = get_experiment_history(
        experiment=experiment,
        namespace=namespace,
        limit=limit,
    )

    if not records:
        print("No experiment history found.")
        return

    print(
        f"\n{'ID':36} "
        f"{'EXPERIMENT':22} "
        f"{'RESULT':12} "
        f"{'RECOVERY':12} "
        f"{'NAMESPACE'}"
    )

    print("-" * 105)

    for record in records:
        recovery = record["recovery_seconds"]

        recovery_text = (
            f"{recovery:.3f}s"
            if recovery is not None
            else "N/A"
        )

        print(
            f"{record['id'][:36]:36} "
            f"{record['experiment']:22} "
            f"{record['result']:12} "
            f"{recovery_text:12} "
            f"{record['namespace']}"
        )

        if record["error"]:
            print(f"  Error: {record['error']}")

    print(f"\nShowing {len(records)} experiment(s).")


def show_history_stats(experiment=None, namespace=None, limit=100):
    if limit < 1:
        raise ValueError("Statistics limit must be at least 1.")

    summaries = get_experiment_stats(
        experiment=experiment,
        namespace=namespace,
        limit=limit,
    )

    if not summaries:
        print("No experiment history found.")
        return

    print("\n========== EXPERIMENT STATISTICS ==========")
    print(f"Records considered: Latest {limit} matching runs")
    print()

    header = (
        f"{'EXPERIMENT':22} "
        f"{'NAMESPACE':12} "
        f"{'RUNS':6} "
        f"{'RECOVERED':10} "
        f"{'FAILED':7} "
        f"{'SUCCESS':9} "
        f"{'MEAN':10} "
        f"{'MEDIAN':10} "
        f"{'P95':10} "
        f"{'MIN':10} "
        f"{'MAX':10}"
    )

    print(header)
    print("-" * len(header))

    for item in summaries:
        def duration(value):
            return f"{value:.3f}s" if value is not None else "N/A"

        print(
            f"{item['experiment'][:22]:22} "
            f"{item['namespace'][:12]:12} "
            f"{item['total_runs']:<6} "
            f"{item['recovered_runs']:<10} "
            f"{item['failed_runs']:<7} "
            f"{item['success_rate']:>7.2f}% "
            f"{duration(item['mean']):10} "
            f"{duration(item['median']):10} "
            f"{duration(item['p95']):10} "
            f"{duration(item['min']):10} "
            f"{duration(item['max']):10}"
        )

    print("\nRecovery statistics are calculated from recovered runs")
    print("with a recorded recovery duration.")
    print("Success rate = recovered runs / all recorded runs.")


def main():
    parser = argparse.ArgumentParser(
        description="KubeResilience Lab experiment controller"
    )

    subparsers = parser.add_subparsers(
        dest="command",
        required=True,
    )

    status_parser = subparsers.add_parser(
        "status",
        help="Show workload health",
    )

    delete_parser = subparsers.add_parser(
        "delete-pod",
        help="Delete a Pod and measure recovery",
    )

    crash_parser = subparsers.add_parser(
        "crash-container",
        help="Terminate a container and measure restart recovery",
    )

    readiness_parser = subparsers.add_parser(
        "readiness-failure",
        help="Inject readiness failure and measure endpoint changes",
    )

    drain_parser = subparsers.add_parser(
        "drain-node",
        help="Simulate worker disruption using a PDB-protected eviction",
    )

    events_parser = subparsers.add_parser(
        "events",
        help="Watch Kubernetes events",
    )

    for command_parser in (
        status_parser,
        delete_parser,
        crash_parser,
        readiness_parser,
        drain_parser,
    ):
        command_parser.add_argument(
            "--namespace",
            default="krlab",
        )

        command_parser.add_argument(
            "--deployment",
            default="resilience-demo",
        )

        command_parser.add_argument(
            "--service",
            default="resilience-demo",
        )

    delete_parser.add_argument("--target-pod", default=None)
    delete_parser.add_argument("--timeout", type=int, default=120)

    crash_parser.add_argument("--target-pod", default=None)
    crash_parser.add_argument("--container", default="api")
    crash_parser.add_argument("--timeout", type=int, default=90)

    readiness_parser.add_argument("--target-pod", default=None)
    readiness_parser.add_argument("--timeout", type=int, default=60)
    readiness_parser.add_argument("--container", default="api")

    drain_parser.add_argument(
        "--target-node",
        default=None,
        help="Worker node to disrupt; defaults to the first eligible worker",
    )
    drain_parser.add_argument(
        "--timeout",
        type=int,
        default=180,
    )

    events_parser.add_argument(
        "--namespace",
        default="krlab",
    )
    history_parser = subparsers.add_parser(
    "history",
    help="View previously executed experiments",
    )
    history_subparsers = history_parser.add_subparsers(
        dest="history_action",
    )

    stats_parser = history_subparsers.add_parser(
        "stats",
        help="Show aggregate experiment statistics",
    )

    stats_parser.add_argument("--experiment", default=None)
    stats_parser.add_argument("--namespace", default=None)
    stats_parser.add_argument("--limit", type=int, default=100)


    history_parser.add_argument(
        "--experiment",
        default=None,
    )

    history_parser.add_argument(
        "--namespace",
        default=None,
    )

    history_parser.add_argument(
        "--limit",
        type=int,
        default=20,
    )


    args = parser.parse_args()

    if args.command == "history":
        if args.history_action == "stats":
            show_history_stats(
                experiment=args.experiment,
                namespace=args.namespace,
                limit=args.limit,
            )
        else:
            show_history(
                experiment=args.experiment,
                namespace=args.namespace,
                limit=args.limit,
            )

        return
    try:
        clients = get_clients()

        core = clients["core"]
        apps = clients["apps"]
        discovery = clients["discovery"]

        if args.command == "status":
            show_status(
                core,
                apps,
                discovery,
                args.namespace,
                args.deployment,
                args.service,
            )

        elif args.command == "delete-pod":
            result = run_pod_deletion(
                core=core,
                apps=apps,
                discovery=discovery,
                namespace=args.namespace,
                deployment_name=args.deployment,
                service_name=args.service,
                target_pod=args.target_pod,
                timeout=args.timeout,
            )
            save_experiment_result(result)
            publish_experiment_result(result)
            print(json.dumps(result, indent=2))

        elif args.command == "crash-container":
            result = run_container_crash(
                core=core,
                apps=apps,
                discovery=discovery,
                namespace=args.namespace,
                deployment_name=args.deployment,
                service_name=args.service,
                target_pod=args.target_pod,
                container_name=args.container,
                timeout=args.timeout,
            )
            save_experiment_result(result)
            publish_experiment_result(result)
            print(json.dumps(result, indent=2))

        elif args.command == "readiness-failure":
            result = run_readiness_failure(
                core=core,
                apps=apps,
                discovery=discovery,
                namespace=args.namespace,
                deployment_name=args.deployment,
                service_name=args.service,
                target_pod=args.target_pod,
                container_name=args.container,
                timeout=args.timeout,
            )
            save_experiment_result(result)
            publish_experiment_result(result)
            print(json.dumps(result, indent=2))

        elif args.command == "drain-node":
            result = run_node_drain(
                core=core,
                apps=apps,
                discovery=discovery,
                namespace=args.namespace,
                deployment_name=args.deployment,
                service_name=args.service,
                target_node=args.target_node,
                timeout=args.timeout,
            )
            save_experiment_result(result)
            publish_experiment_result(result)
            print(json.dumps(result, indent=2))

        elif args.command == "events":
            watch_events(core, args.namespace)

    except ApiException as exc:
        record_failure(args, exc)
        print(f"Kubernetes API error: {exc}")
        raise SystemExit(1)

    except (RuntimeError, ValueError, TimeoutError) as exc:
        record_failure(args, exc)
        print(f"Experiment failed: {exc}")
        raise SystemExit(1)
    
    except ApiException as exc:
        print(f"Kubernetes API error: {exc}")
        raise SystemExit(1)

    except (RuntimeError, ValueError, TimeoutError) as exc:
        print(f"Experiment failed: {exc}")
        raise SystemExit(1)


if __name__ == "__main__":
    main()
