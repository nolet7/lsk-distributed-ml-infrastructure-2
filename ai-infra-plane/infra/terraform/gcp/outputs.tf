output "network_name" {
  value = google_compute_network.this.name
}

output "subnetwork_name" {
  value = google_compute_subnetwork.private.name
}

output "cluster_name" {
  value = google_container_cluster.this.name
}

output "workload_identity_pool" {
  value = "${var.project_id}.svc.id.goog"
}

output "serving_service_account" {
  value = google_service_account.serving.email
}

output "router_name" {
  value = google_compute_router.this.name
}

output "nat_name" {
  value = google_compute_router_nat.this.name
}
