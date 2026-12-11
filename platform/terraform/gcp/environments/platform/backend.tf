terraform {
  # Bucket/prefix supplied via -backend-config="bucket=..." -backend-config="prefix=..."
  # at init time by scripts/bootstrap/deploy.py (ADR-070).
  backend "gcs" {
    bucket = "OVERRIDDEN_VIA_BACKEND_CONFIG"
    prefix = "OVERRIDDEN_VIA_BACKEND_CONFIG"
  }
}
