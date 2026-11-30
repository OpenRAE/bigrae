terraform {
  # Dedicated EKS state. The deploy command supplies bucket, key, and region at init time from the
  # deployment input bundle.
  backend "s3" {
    encrypt      = true
    use_lockfile = true
  }
}
