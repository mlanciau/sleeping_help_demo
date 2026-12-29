output "cloud_run_service_url" {
  description = "HTTPS endpoint of the deployed Sleep Helper Cloud Run service."
  value       = google_cloud_run_v2_service.sleep_helper.uri
}

output "service_account_email" {
  description = "Least-privilege runtime service account attached to Cloud Run."
  value       = google_service_account.agent_runtime.email
}

output "artifact_registry_repository" {
  description = "Artifact Registry Docker repository for Sleep Helper images."
  value       = "${var.region}-docker.pkg.dev/${var.project_id}/${google_artifact_registry_repository.agent_repo.repository_id}"
}

output "audio_artifacts_bucket" {
  description = "GCS bucket storing versioned ADK audio artifacts."
  value       = google_storage_bucket.audio_artifacts.name
}

output "optional_api_key_secret_id" {
  description = "Secret Manager secret resource ID for optional API key storage."
  value       = google_secret_manager_secret.optional_api_key.id
}
