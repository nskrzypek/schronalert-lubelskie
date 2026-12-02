variable "project_id" {
  description = "Google Cloud project ID."
  type        = string
}

variable "region" {
  description = "Region for Cloud Run, Artifact Registry and Cloud SQL (Warsaw by default)."
  type        = string
  default     = "europe-central2"
}

variable "service_name" {
  description = "Cloud Run service name."
  type        = string
  default     = "schronalert"
}

variable "image" {
  description = "Container image, e.g. europe-central2-docker.pkg.dev/<project>/schronalert/schronalert:<tag>. Leave empty to use a placeholder until the first build."
  type        = string
  default     = ""
}

variable "use_vertex_ai" {
  description = "Use Vertex AI with the service account (recommended, no API key)."
  type        = bool
  default     = true
}

variable "create_gemini_api_key_secret" {
  description = "Create a Secret Manager secret for a Gemini API key (value added out-of-band, never in Terraform state)."
  type        = bool
  default     = false
}

variable "enable_cloud_sql" {
  description = "Provision Cloud SQL for PostgreSQL for persistent ADK sessions."
  type        = bool
  default     = true
}

variable "enable_cloud_dlp" {
  description = "Redact PII with Cloud Sensitive Data Protection (DLP) before logging/memory storage."
  type        = bool
  default     = true
}

variable "min_instances" {
  type    = number
  default = 0
}

variable "max_instances" {
  type    = number
  default = 5
}

variable "allow_unauthenticated" {
  description = "Expose the service publicly (demo). Keep false for internal use behind IAP/IAM."
  type        = bool
  default     = false
}
