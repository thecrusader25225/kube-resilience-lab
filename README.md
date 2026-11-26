# KubeResilience Lab

A Kubernetes resilience testing and observability lab for injecting controlled failures, evaluating workload recovery, and measuring application availability.

### Overview

KubeResilience Lab automates failure-injection experiments against a Kubernetes workload and evaluates how the cluster responds.

It combines a Python experiment controller with Kubernetes-native recovery mechanisms, Prometheus metrics, Grafana dashboards, and persistent experiment history.

### Architecture

| Component | Purpose |
|---|---|
| Kubernetes (Kind) | Multi-node test cluster |
| FastAPI | Demo application |
| Python | Experiment controller and failure injection |
| Prometheus | Metrics collection |
| Grafana | Monitoring and visualization |
| Blackbox Exporter | HTTP availability and latency probes |
| Pushgateway | Experiment metric publishing |
| SQLite | Experiment history and statistics |

### Features

- Automated Kubernetes failure injection
- Pod deletion and container crash experiments
- Readiness failure and endpoint recovery testing
- PDB-protected Pod eviction
- Recovery-time measurement
- Pod readiness and EndpointSlice monitoring
- Container restart tracking
- Application metrics and HTTP probing
- Persistent experiment history using SQLite
- Grafana dashboard for observability

### Experiment Statistics

Results aggregated from 100 recorded experiment attempts using SQLite experiment history.

| Experiment | Runs | Recovered | Failed | Success Rate |
|---|---:|---:|---:|---:|
| Container crash | 20 | 13 | 7 | 65% |
| Worker-node disruption | 40 | 30 | 10 | 75% |
| Pod deletion | 20 | 20 | 0 | 100% |
| Readiness failure | 20 | 10 | 10 | 50% |
| **Overall** | **100** | **73** | **27** | **73%** |

![Experiment statistics from SQLite history](docs/images/experiment-statistics.png)

### Experiments

#### 1. Pod Deletion

Tests Kubernetes Deployment self-healing by deleting a running Pod and measuring replacement and endpoint recovery.

- Runs: 20
- Successful recoveries: 20
- Success rate: 100%
- Mean recovery time: 5.135 seconds
- P95 recovery time: 5.180 seconds

![Pod deletion](docs/images/pod-deletion.png)

#### 2. Container Crash

Terminates the application container and measures restart behaviour and recovery time.

- Runs: 20
- Successful recoveries: 13
- Failed recoveries: 7
- Success rate: 65%
- Mean recovery time: 30.094 seconds
- Median recovery time: 27.227 seconds
- P95 recovery time: 68.299 seconds

Repeated crashes expose Kubernetes container restart backoff behaviour.

![Container crash](docs/images/container-crash.png)

#### 3. Readiness Failure

Injects readiness failures and measures Service endpoint removal and restoration.

- Runs: 20
- Successful recoveries: 10
- Failed recoveries: 10
- Success rate: 50%

Recovery durations are currently unavailable in the aggregate history because successful records do not contain recorded recovery times.

![Readiness failure](docs/images/readiness-failure.png)

#### 4. Worker-Node Disruption

Tests voluntary Pod eviction using the Kubernetes Eviction API and a Pod Disruption Budget configured with `minAvailable: 2`.

- Runs: 40
- Successful recoveries: 30
- Failed recoveries: 10
- Success rate: 75%
- Mean recovery time: 5.231 seconds
- Median recovery time: 5.219 seconds
- P95 recovery time: 5.264 seconds

During the observed eviction experiment, available endpoints decreased from 3 to 2 before returning to 3.

![Worker disruption](docs/images/node-disruption.png)

#### 5. Combined Execution

All four experiment types were also executed together in two combined test sessions.

![Combined experiment execution](docs/images/combined-experiments.png)

The Grafana dashboard captures experiment recovery status, workload availability, container restart activity, HTTP behaviour, and resource utilization.

### Observability

The Grafana dashboard tracks:

- Latest experiment status and recovery time
- Ready Pods and Service endpoints
- Container restart delta
- HTTP request rate and 5xx error rate
- P95 request latency
- Service availability probes
- Pod CPU and memory utilization
- Deployment replicas and node readiness

Prometheus collects application and infrastructure metrics, while Blackbox Exporter probes the application readiness endpoint independently.

### Experiment History

Experiment results are persisted in SQLite, including:

- Experiment type and result
- Start and completion timestamps
- Recovery duration
- Detailed experiment metadata
- Failure information

View experiment history and aggregate statistics:

```bash
python -m controller.cli history

python -m controller.cli history stats
```

### Project Structure

```text
kube-resilience-lab/
├── app/
│   └── main.py
├── controller/
│   ├── cli.py
│   ├── k8s.py
│   ├── metrics.py
│   ├── history.py
│   └── experiments/
│       ├── pod_delete.py
│       ├── container_crash.py
│       ├── readiness_failure.py
│       └── node_drain.py
├── k8s/
├── monitoring/
├── docs/
│   └── images/
└── README.md
```

### To set up locally

#### Prerequisites

Install the following tools:

- Docker
- kubectl
- Kind
- Helm 3
- Python 3.11+
- Git

Verify the installations:

```bash
docker --version
kubectl version --client
kind version
helm version
python3 --version
```

#### Clone the Repository

```bash
git clone https://github.com/<username>/kube-resilience-lab.git
cd kube-resilience-lab
```

#### Create the Kubernetes Cluster

KubeResilience Lab uses a four-node Kind cluster.

Create a Kind configuration:

```yaml
# kind-config.yaml
kind: Cluster
apiVersion: kind.x-k8s.io/v1alpha4

nodes:
  - role: control-plane
  - role: worker
  - role: worker
  - role: worker
```

Create the cluster:

```bash
kind create cluster \
  --name krlab \
  --config kind-config.yaml \
  --image kindest/node:v1.34.0
```

Verify the nodes:

```bash
kubectl get nodes
kubectl cluster-info --context kind-krlab
```

#### Deploy the Demo Application

Build the application image using the image name and tag configured in `k8s/deployment.yaml`.

```bash
docker build -t kube-resilience-demo:v0.2.0 .
```

Load the image into Kind:

```bash
kind load docker-image kube-resilience-demo:v0.2.0 \
  --name krlab
```

Create the application namespace and deploy the Kubernetes manifests:

```bash
kubectl create namespace krlab

kubectl apply -f k8s/ -n krlab
```

Verify the deployment:

```bash
kubectl get pods -n krlab -o wide
kubectl get svc -n krlab
kubectl get pdb -n krlab
```

The application runs with three replicas and uses Kubernetes health probes and a Pod Disruption Budget.

#### Install the Observability Stack

Add the Prometheus Community Helm repository:

```bash
helm repo add prometheus-community \
  https://prometheus-community.github.io/helm-charts

helm repo update
```

Install kube-prometheus-stack:

```bash
helm upgrade --install krlab-observability \
  prometheus-community/kube-prometheus-stack \
  --version 93.4.0 \
  --namespace monitoring \
  --create-namespace \
  --set prometheus.prometheusSpec.replicas=1 \
  --set prometheus.prometheusSpec.retention=3d \
  --set prometheus.prometheusSpec.retentionSize=2GB \
  --set prometheus.prometheusSpec.scrapeInterval=15s \
  --set prometheus.prometheusSpec.evaluationInterval=15s \
  --set prometheus.prometheusSpec.serviceMonitorSelectorNilUsesHelmValues=false \
  --set prometheus.prometheusSpec.serviceMonitorNamespaceSelector='{}' \
  --set prometheus.prometheusSpec.podMonitorSelectorNilUsesHelmValues=false \
  --set prometheus.prometheusSpec.podMonitorNamespaceSelector='{}'
```

Install Blackbox Exporter:

```bash
helm upgrade --install krlab-blackbox \
  prometheus-community/prometheus-blackbox-exporter \
  --version 11.21.3 \
  --namespace monitoring \
  -f monitoring/blackbox-values.yaml
```

Install Pushgateway:

```bash
helm upgrade --install krlab-pushgateway \
  prometheus-community/prometheus-pushgateway \
  --namespace monitoring \
  --set serviceMonitor.enabled=true
```

Apply the application ServiceMonitor:

```bash
kubectl apply \
  -f monitoring/resilience-demo-servicemonitor.yaml
```

Verify monitoring components:

```bash
kubectl get pods -n monitoring
kubectl get servicemonitors -A
```

#### Access Grafana and Prometheus

Start Grafana port forwarding:

```bash
kubectl port-forward \
  -n monitoring \
  svc/krlab-observability-grafana 3000:80
```

Open:

```text
http://localhost:3000
```

Start Prometheus port forwarding in another terminal:

```bash
kubectl port-forward \
  -n monitoring \
  svc/krlab-observability-kube-p-prometheus 9090:9090
```

Open:

```text
http://localhost:9090
```

Pushgateway can be accessed using:

```bash
kubectl port-forward \
  -n monitoring \
  svc/krlab-pushgateway-prometheus-pushgateway 9091:9091
```

#### Configure the Experiment Controller

Create and activate a Python virtual environment:

```bash
python3 -m venv .venv
source .venv/bin/activate
```

Install dependencies:

```bash
pip install -r requirements.txt
```

The controller uses the current Kubernetes context by default.

Verify connectivity:

```bash
kubectl config current-context
kubectl get pods -n krlab
```

Configure the Pushgateway endpoint if necessary:

```bash
export PUSHGATEWAY_URL=http://localhost:9091
```

#### Run Experiments

Check the available commands:

```bash
python -m controller.cli --help
```

Run the individual experiments:

```bash
python -m controller.cli status

python -m controller.cli delete-pod

python -m controller.cli crash-container

python -m controller.cli readiness-failure

python -m controller.cli drain-node

python -m controller.cli events
```

Check command-specific arguments using:

```bash
python -m controller.cli delete-pod --help
python -m controller.cli crash-container --help
python -m controller.cli readiness-failure --help
python -m controller.cli drain-node --help
```

#### Inspect Experiment History

View individual experiment records:

```bash
python -m controller.cli history
```

View aggregate statistics:

```bash
python -m controller.cli history stats
```

Filter statistics by experiment or namespace:

```bash
python -m controller.cli history stats \
  --experiment pod-deletion

python -m controller.cli history stats \
  --namespace krlab
```

#### Verify Metrics

Inspect experiment metrics published to Pushgateway:

```bash
curl -s http://localhost:9091/metrics | grep krlab_experiment
```

Useful Prometheus queries:

```promql
probe_success{target="resilience-demo"}
```

```promql
probe_duration_seconds{target="resilience-demo"}
```

```promql
krlab_experiment_recovery_seconds
```

```promql
krlab_experiment_success
```

### Cleanup

Delete the Kubernetes cluster:

```bash
kind delete cluster --name krlab
```

Remove the Helm releases if you want to retain the cluster but remove monitoring:

```bash
helm uninstall krlab-observability -n monitoring
helm uninstall krlab-blackbox -n monitoring
helm uninstall krlab-pushgateway -n monitoring
```


### Limitations

- Worker disruption currently tests voluntary Pod eviction, not abrupt node failure.
- Container restart backoff can significantly increase recovery time.
- Pushgateway retains the latest published result per experiment grouping; SQLite retains individual runs.

### Future Work

- Involuntary node failure simulation
- Historical recovery-time visualization
- Availability and HTTP error-rate validation
- Additional resilience scenarios and statistical analysis
