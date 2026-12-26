"""Kubernetes, Helm, GitOps, and Terraform manifest checks."""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
K8S = ROOT / "k8s"
CHART = K8S / "charts" / "ai-model-serving"
TERRAFORM = ROOT / "infra" / "terraform"


def _load_yaml_documents(path: Path) -> list[object]:
    with path.open() as handle:
        return [doc for doc in yaml.safe_load_all(handle) if doc is not None]


def test_all_yaml_files_parse() -> None:
    yaml_files = [
        path
        for path in list(ROOT.rglob("*.yaml")) + list(ROOT.rglob("*.yml"))
        if "templates" not in path.parts
    ]
    assert yaml_files
    for path in yaml_files:
        docs = _load_yaml_documents(path)
        assert docs, f"{path} contained no YAML documents"


def test_grafana_dashboards_are_json() -> None:
    dashboards = list((ROOT / "observability" / "grafana" / "dashboards").glob("*.json"))
    assert dashboards
    for path in dashboards:
        payload = json.loads(path.read_text())
        assert payload["panels"]


def test_helm_chart_security_and_network_policy() -> None:
    helm = shutil.which("helm")
    if helm is None:
        values = yaml.safe_load((CHART / "values-prod.yaml").read_text())
        assert values["podDisruptionBudget"]["minAvailable"] == 2
        assert values["autoscaling"]["hpa"]["enabled"] is False
        assert values["autoscaling"]["keda"]["enabled"] is True
        network = (CHART / "templates" / "networkpolicy.yaml").read_text()
        deployment = (CHART / "templates" / "deployment.yaml").read_text()
        assert "NetworkPolicy" in network
        assert "readOnlyRootFilesystem" in deployment
        return

    rendered = subprocess.check_output(
        [
            helm,
            "template",
            "ai-model-serving",
            str(CHART),
            "-f",
            str(CHART / "values-prod.yaml"),
            "--namespace",
            "ai-infra-prod",
        ],
        text=True,
    )
    docs = [doc for doc in yaml.safe_load_all(rendered) if doc]
    kinds = {doc["kind"] for doc in docs}
    assert "Deployment" in kinds
    assert "NetworkPolicy" in kinds
    assert "HorizontalPodAutoscaler" not in kinds
    assert "PodDisruptionBudget" in kinds
    assert "ScaledObject" in kinds
    deployment = next(doc for doc in docs if doc["kind"] == "Deployment")
    container = deployment["spec"]["template"]["spec"]["containers"][0]
    security = container["securityContext"]
    assert security["runAsNonRoot"] is True
    assert security["readOnlyRootFilesystem"] is True
    assert security["allowPrivilegeEscalation"] is False
    assert "ALL" in security["capabilities"]["drop"]
    policies = [doc for doc in docs if doc["kind"] == "NetworkPolicy"]
    assert any(policy["metadata"]["name"].endswith("-default-deny") for policy in policies)


def test_argocd_and_rollouts_manifests() -> None:
    application_set = yaml.safe_load((K8S / "argocd" / "applicationset.yaml").read_text())
    elements = application_set["spec"]["generators"][0]["list"]["elements"]
    environments = {item["environment"] for item in elements}
    assert environments == {"dev", "staging", "prod"}
    rollout = yaml.safe_load((K8S / "rollouts" / "canary-rollout.yaml").read_text())
    steps = rollout["spec"]["strategy"]["canary"]["steps"]
    assert {"setWeight": 10} in steps
    assert any("analysis" in step for step in steps)
    analysis = yaml.safe_load((K8S / "rollouts" / "analysis-template.yaml").read_text())
    metric_names = {metric["name"] for metric in analysis["spec"]["metrics"]}
    assert metric_names == {"error-rate", "p95-ttft"}


def test_terraform_modules_and_envs_exist() -> None:
    for relative in (
        "modules/vpc/main.tf",
        "modules/eks/main.tf",
        "modules/iam_irsa/main.tf",
        "modules/private_endpoints/main.tf",
        "envs/dev/main.tf",
        "envs/staging/main.tf",
        "envs/prod/main.tf",
        "gcp/main.tf",
        "gcp/variables.tf",
        "gcp/outputs.tf",
        "gcp/versions.tf",
    ):
        assert (TERRAFORM / relative).is_file()
    readme = (TERRAFORM / "README.md").read_text()
    assert "never runs `terraform apply`" in readme


def test_slo_and_runbooks_exist() -> None:
    slo = yaml.safe_load((ROOT / "observability" / "slo.yaml").read_text())
    names = {item["name"] for item in slo["objectives"]}
    assert names == {"availability", "p95_ttft"}
    for relative in (
        "observability/alerts.yaml",
        "observability/slo.yaml",
        "observability/slo-rules.yaml",
        "k8s/rollouts/analysis-template.yaml",
    ):
        assert "clamp_min" not in (ROOT / relative).read_text()
    runbooks = ROOT / "sre" / "runbooks"
    for name in ("model-serving-outage.md", "canary-rollback.md", "latency-slo-breach.md"):
        assert (runbooks / name).is_file()
