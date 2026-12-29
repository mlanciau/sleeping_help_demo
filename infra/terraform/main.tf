locals {
  required_apis = toset([
    "aiplatform.googleapis.com",
    "artifactregistry.googleapis.com",
    "cloudtrace.googleapis.com",
    "dlp.googleapis.com",
    "logging.googleapis.com",
    "run.googleapis.com",
    "secretmanager.googleapis.com",
    "storage.googleapis.com",
  ])
}

resource "google_project_service" "enabled_apis" {
  for_each           = local.required_apis
  project            = var.project_id
  service            = each.value
  disable_on_destroy = false
}

# Dedicated least-privilege Service Account for the Sleep Helper Cloud Run service.
resource "google_service_account" "agent_runtime" {
  account_id   = "${var.service_name}-sa"
  display_name = "Sleep Helper ADK Agent Runtime SA"
  project      = var.project_id
}

resource "google_project_iam_member" "agent_roles" {
  for_each = toset([
    "roles/aiplatform.user",
    "roles/cloudtrace.agent",
    "roles/logging.logWriter",
    "roles/dlp.user",
  ])
  project = var.project_id
  role    = each.value
  member  = "serviceAccount:${google_service_account.agent_runtime.email}"
}

# Container image registry.
resource "google_artifact_registry_repository" "agent_repo" {
  location      = var.region
  repository_id = var.service_name
  description   = "Container images for Sleep Helper ADK agent"
  format        = "DOCKER"

  depends_on = [google_project_service.enabled_apis]
}

# Persistent GCS bucket for ADK audio artifacts (.wav / .mp3).
resource "google_storage_bucket" "audio_artifacts" {
  name                        = "${var.project_id}-${var.service_name}-artifacts"
  location                    = var.region
  uniform_bucket_level_access = true
  force_destroy               = false

  lifecycle_rule {
    condition {
      age = 30
    }
    action {
      type = "Delete"
    }
  }

  depends_on = [google_project_service.enabled_apis]
}

resource "google_storage_bucket_iam_member" "artifact_bucket_access" {
  bucket = google_storage_bucket.audio_artifacts.name
  role   = "roles/storage.objectAdmin"
  member = "serviceAccount:${google_service_account.agent_runtime.email}"
}

# Secret Manager container for optional external API keys (never hardcoded in Terraform).
# Populate out-of-band via:
#   printf '%s' "$VALUE" | gcloud secrets versions add <secret_id> --data-file=-
resource "google_secret_manager_secret" "optional_api_key" {
  secret_id = "${var.service_name}-gemini-api-key"
  project   = var.project_id

  replication {
    auto {}
  }

  depends_on = [google_project_service.enabled_apis]
}

resource "google_secret_manager_secret_iam_member" "secret_accessor" {
  project   = var.project_id
  secret_id = google_secret_manager_secret.optional_api_key.secret_id
  role      = "roles/secretmanager.secretAccessor"
  member    = "serviceAccount:${google_service_account.agent_runtime.email}"
}

# Serverless Cloud Run v2 Service configured to scale to zero when idle.
resource "google_cloud_run_v2_service" "sleep_helper" {
  name     = var.service_name
  location = var.region
  project  = var.project_id
  ingress  = "INGRESS_TRAFFIC_ALL"

  template {
    service_account = google_service_account.agent_runtime.email

    scaling {
      min_instance_count = 0
      max_instance_count = 5
    }

    containers {
      image = var.container_image

      ports {
        container_port = 8080
      }

      resources {
        limits = {
          cpu    = "1"
          memory = "1Gi"
        }
      }

      env {
        name  = "ENVIRONMENT"
        value = "production"
      }
      env {
        name  = "GOOGLE_GENAI_USE_ENTERPRISE"
        value = "true"
      }
      env {
        name  = "GOOGLE_CLOUD_PROJECT"
        value = var.project_id
      }
      env {
        name  = "GOOGLE_CLOUD_LOCATION"
        value = "global"
      }
      env {
        name  = "ARTIFACT_SERVICE_URI"
        value = "gs://${google_storage_bucket.audio_artifacts.name}"
      }
      env {
        name  = "OTEL_EXPORT_TO_CLOUD"
        value = "true"
      }
      env {
        name  = "ENABLE_SECRET_MANAGER"
        value = "true"
      }
      env {
        name  = "ENABLE_CLOUD_DLP"
        value = tostring(var.enable_cloud_dlp)
      }
      env {
        name  = "ENABLE_MODEL_ARMOR"
        value = tostring(var.enable_model_armor)
      }
      env {
        name  = "MODEL_ARMOR_TEMPLATE_ID"
        value = var.model_armor_template_id
      }

      startup_probe {
        http_get {
          path = "/healthz"
          port = 8080
        }
        initial_delay_seconds = 5
        period_seconds        = 5
        failure_threshold     = 6
      }

      liveness_probe {
        http_get {
          path = "/healthz"
          port = 8080
        }
        period_seconds = 30
      }
    }
  }

  depends_on = [
    google_project_service.enabled_apis,
    google_project_iam_member.agent_roles,
    google_storage_bucket_iam_member.artifact_bucket_access,
    google_secret_manager_secret_iam_member.secret_accessor,
  ]
}

resource "google_cloud_run_v2_service_iam_member" "public_invoker" {
  count    = var.allow_unauthenticated ? 1 : 0
  project  = var.project_id
  location = var.region
  name     = google_cloud_run_v2_service.sleep_helper.name
  role     = "roles/run.invoker"
  member   = "allUsers"
}
