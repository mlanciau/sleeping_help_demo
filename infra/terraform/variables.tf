variable "project_id" {
  description = "Google Cloud project ID where Sleep Helper resources will be provisioned."
  type        = string
}

variable "region" {
  description = "Google Cloud region for Cloud Run, Artifact Registry, and GCS artifacts."
  type        = string
  default     = "us-central1"
}

variable "service_name" {
  description = "Name of the Cloud Run service and naming prefix for supporting resources."
  type        = string
  default     = "sleep-helper-agent"
}

variable "container_image" {
  description = "Container image URI built from the root Dockerfile (e.g., REGION-docker.pkg.dev/PROJECT/sleep-helper/sleep-helper:latest)."
  type        = string
}

variable "enable_cloud_dlp" {
  description = "Enable Google Cloud Sensitive Data Protection (Cloud DLP) for PII redaction."
  type        = bool
  default     = false
}

variable "enable_model_armor" {
  description = "Enable Google Cloud Model Armor prompt screening in the guardrails plugin."
  type        = bool
  default     = false
}

variable "model_armor_template_id" {
  description = "Optional Model Armor template ID when enable_model_armor is true."
  type        = string
  default     = ""
}

variable "allow_unauthenticated" {
  description = "Allow public unauthenticated access to Cloud Run (keep false for private training demos)."
  type        = bool
  default     = false
}
