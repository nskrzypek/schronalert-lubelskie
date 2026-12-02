# SchronAlert – infrastructure as code (Google Cloud).
#
# Provisions: required APIs, Artifact Registry, a least-privilege service
# account, Secret Manager secrets (values never stored in Terraform), optional
# Cloud SQL PostgreSQL for persistent ADK sessions, and the Cloud Run service
# with secrets injected via `secret_key_ref`, Cloud Trace and Cloud Logging.

locals {
  apis = [
    "run.googleapis.com",
    "artifactregistry.googleapis.com",
    "aiplatform.googleapis.com",
    "secretmanager.googleapis.com",
    "cloudtrace.googleapis.com",
    "logging.googleapis.com",
    "monitoring.googleapis.com",
    "dlp.googleapis.com",
    "sqladmin.googleapis.com",
    "cloudbuild.googleapis.com",
  ]
  image = var.image != "" ? var.image : "us-docker.pkg.dev/cloudrun/container/hello"
  sa_roles = [
    "roles/aiplatform.user",
    "roles/cloudtrace.agent",
    "roles/logging.logWriter",
    "roles/monitoring.metricWriter",
    "roles/dlp.user",
    "roles/cloudsql.client",
  ]
}

resource "google_project_service" "apis" {
  for_each           = toset(local.apis)
  service            = each.value
  disable_on_destroy = false
}

resource "google_artifact_registry_repository" "images" {
  location      = var.region
  repository_id = var.service_name
  format        = "DOCKER"
  description   = "SchronAlert container images"
  depends_on    = [google_project_service.apis]
}

resource "google_service_account" "agent" {
  account_id   = "${var.service_name}-agent"
  display_name = "SchronAlert agent runtime (least privilege)"
}

resource "google_project_iam_member" "agent_roles" {
  for_each = toset(local.sa_roles)
  project  = var.project_id
  role     = each.value
  member   = "serviceAccount:${google_service_account.agent.email}"
}

# --------------------------------------------------------------------------
# Secrets – containers only. Values are added out-of-band:
#   echo -n "$KEY" | gcloud secrets versions add GOOGLE_API_KEY --data-file=-
# --------------------------------------------------------------------------
resource "google_secret_manager_secret" "gemini_api_key" {
  count     = var.create_gemini_api_key_secret ? 1 : 0
  secret_id = "GOOGLE_API_KEY"
  replication {
    auto {}
  }
  depends_on = [google_project_service.apis]
}

resource "google_secret_manager_secret_iam_member" "gemini_api_key_access" {
  count     = var.create_gemini_api_key_secret ? 1 : 0
  secret_id = google_secret_manager_secret.gemini_api_key[0].id
  role      = "roles/secretmanager.secretAccessor"
  member    = "serviceAccount:${google_service_account.agent.email}"
}

# --------------------------------------------------------------------------
# Persistent sessions: Cloud SQL for PostgreSQL (private to the SA via connector)
# --------------------------------------------------------------------------
resource "random_password" "db" {
  count   = var.enable_cloud_sql ? 1 : 0
  length  = 32
  special = false
}

resource "google_sql_database_instance" "sessions" {
  count            = var.enable_cloud_sql ? 1 : 0
  name             = "${var.service_name}-sessions"
  database_version = "POSTGRES_16"
  region           = var.region
  settings {
    tier              = "db-f1-micro"
    availability_type = "ZONAL"
    backup_configuration {
      enabled = true
    }
    ip_configuration {
      ipv4_enabled = true
      ssl_mode     = "ENCRYPTED_ONLY"
    }
  }
  deletion_protection = true
  depends_on          = [google_project_service.apis]
}

resource "google_sql_database" "sessions" {
  count    = var.enable_cloud_sql ? 1 : 0
  name     = "schronalert"
  instance = google_sql_database_instance.sessions[0].name
}

resource "google_sql_user" "app" {
  count    = var.enable_cloud_sql ? 1 : 0
  name     = "schronalert"
  instance = google_sql_database_instance.sessions[0].name
  password = random_password.db[0].result
}

# The full DB URL is itself a secret, injected into Cloud Run as SESSION_DB_URL.
resource "google_secret_manager_secret" "session_db_url" {
  count     = var.enable_cloud_sql ? 1 : 0
  secret_id = "SESSION_DB_URL"
  replication {
    auto {}
  }
  depends_on = [google_project_service.apis]
}

resource "google_secret_manager_secret_version" "session_db_url" {
  count       = var.enable_cloud_sql ? 1 : 0
  secret      = google_secret_manager_secret.session_db_url[0].id
  secret_data = "postgresql+asyncpg://schronalert:${random_password.db[0].result}@/schronalert?host=/cloudsql/${google_sql_database_instance.sessions[0].connection_name}"
}

resource "google_secret_manager_secret_iam_member" "session_db_url_access" {
  count     = var.enable_cloud_sql ? 1 : 0
  secret_id = google_secret_manager_secret.session_db_url[0].id
  role      = "roles/secretmanager.secretAccessor"
  member    = "serviceAccount:${google_service_account.agent.email}"
}

# --------------------------------------------------------------------------
# Cloud Run service
# --------------------------------------------------------------------------
resource "google_cloud_run_v2_service" "agent" {
  name     = var.service_name
  location = var.region
  ingress  = "INGRESS_TRAFFIC_ALL"

  template {
    service_account = google_service_account.agent.email
    scaling {
      min_instance_count = var.min_instances
      max_instance_count = var.max_instances
    }

    dynamic "volumes" {
      for_each = var.enable_cloud_sql ? [1] : []
      content {
        name = "cloudsql"
        cloud_sql_instance {
          instances = [google_sql_database_instance.sessions[0].connection_name]
        }
      }
    }

    containers {
      image = local.image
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
        name  = "SCHRONALERT_ENV"
        value = "production"
      }
      env {
        name  = "SCHRONALERT_MODEL_BACKEND"
        value = "gemini"
      }
      env {
        name  = "GOOGLE_GENAI_USE_VERTEXAI"
        value = var.use_vertex_ai ? "true" : "false"
      }
      env {
        name  = "GOOGLE_CLOUD_PROJECT"
        value = var.project_id
      }
      env {
        name  = "GOOGLE_CLOUD_LOCATION"
        value = var.region
      }
      env {
        name  = "ENABLE_CLOUD_TRACE"
        value = "true"
      }
      env {
        name  = "ENABLE_CLOUD_DLP"
        value = var.enable_cloud_dlp ? "true" : "false"
      }
      env {
        name  = "MEMORY_BACKEND"
        value = "local_vector"
      }

      dynamic "env" {
        for_each = var.enable_cloud_sql ? [1] : []
        content {
          name = "SESSION_DB_URL"
          value_source {
            secret_key_ref {
              secret  = google_secret_manager_secret.session_db_url[0].secret_id
              version = "latest"
            }
          }
        }
      }

      dynamic "env" {
        for_each = var.create_gemini_api_key_secret ? [1] : []
        content {
          name = "GOOGLE_API_KEY"
          value_source {
            secret_key_ref {
              secret  = google_secret_manager_secret.gemini_api_key[0].secret_id
              version = "latest"
            }
          }
        }
      }

      dynamic "volume_mounts" {
        for_each = var.enable_cloud_sql ? [1] : []
        content {
          name       = "cloudsql"
          mount_path = "/cloudsql"
        }
      }

      startup_probe {
        http_get {
          path = "/healthz"
        }
        initial_delay_seconds = 5
        period_seconds        = 5
        failure_threshold     = 10
      }
      liveness_probe {
        http_get {
          path = "/healthz"
        }
      }
    }
  }

  depends_on = [
    google_project_service.apis,
    google_project_iam_member.agent_roles,
    google_secret_manager_secret_iam_member.session_db_url_access,
  ]
}

resource "google_cloud_run_v2_service_iam_member" "public" {
  count    = var.allow_unauthenticated ? 1 : 0
  name     = google_cloud_run_v2_service.agent.name
  location = var.region
  role     = "roles/run.invoker"
  member   = "allUsers"
}
