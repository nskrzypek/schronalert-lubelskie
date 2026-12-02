output "service_url" {
  description = "Public URL of the SchronAlert Cloud Run service."
  value       = google_cloud_run_v2_service.agent.uri
}

output "service_account_email" {
  value = google_service_account.agent.email
}

output "artifact_registry_repo" {
  value = "${var.region}-docker.pkg.dev/${var.project_id}/${google_artifact_registry_repository.images.repository_id}"
}

output "cloud_sql_connection_name" {
  value = var.enable_cloud_sql ? google_sql_database_instance.sessions[0].connection_name : null
}
