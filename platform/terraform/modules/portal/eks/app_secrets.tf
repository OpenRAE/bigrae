# ------------------------------------------------------------------------------
# Django application keys (#3032)
# ------------------------------------------------------------------------------
# This module owns the canonical "django" secret. Terraform writes only the
# first version; the rotation function owns every later version.
#
# The signing key rotates with a staged next key. django_secret_key signs, and
# django_secret_key_fallbacks starts with the staged key, followed by previous
# keys. A rotation promotes the staged key, stages a new one, and keeps the old
# signing key as a fallback. Pods that start before and after a rotation thus
# accept each other's signatures. entrypoint.sh exports the fallbacks as
# DJANGO_SECRET_KEY_FALLBACKS. The field encryption key never rotates, because
# encrypted rows would need a re-encryption migration.

resource "random_password" "django_secret_key" {
  for_each = toset(["current", "next"])

  length  = 64
  special = false
}

resource "random_id" "field_encryption_key" {
  byte_length = 32
}

resource "aws_secretsmanager_secret_version" "django" {
  secret_id = aws_secretsmanager_secret.platform["django"].id
  secret_string = jsonencode({
    django_secret_key           = random_password.django_secret_key["current"].result
    django_secret_key_fallbacks = [random_password.django_secret_key["next"].result]
    field_encryption_key        = "${random_id.field_encryption_key.b64_url}="
  })

  lifecycle {
    ignore_changes = [secret_string]
  }
}

# ------------------------------------------------------------------------------
# Generated platform secret rotation (#3032)
# ------------------------------------------------------------------------------
# The Django keys rotate with the staged-key strategy. The Guacamole JSON-auth
# key rotates to a new random value; the credential refresh copies it to the
# portal and guacamole-client together.

module "platform_secret_rotation" {
  source = "../secret-rotation"

  name                        = var.cluster_name
  iam_name_prefix             = var.cluster_name
  aws_region                  = var.aws_region
  permissions_boundary_arn    = var.permissions_boundary_arn
  lambda_code_signing         = module.lambda_code_signing.signing
  kms_key_arns                = [aws_kms_key.secrets.arn]
  cloudwatch_logs_kms_key_arn = aws_kms_key.cluster.arn
  log_group_name              = "/aws/eks/${var.cluster_name}/secret-rotation"
  tags                        = var.tags

  secrets = {
    django = {
      arn      = aws_secretsmanager_secret.platform["django"].arn
      strategy = "django-staged"
    }
    guacamole-json-auth = {
      arn      = aws_secretsmanager_secret.platform["guacamole-json-auth"].arn
      strategy = "hex"
    }
  }

}

resource "aws_lambda_permission" "platform_secret_rotation" {
  for_each = toset(["django", "guacamole-json-auth"])

  statement_id  = "AllowSecretsManager-${each.key}"
  action        = "lambda:InvokeFunction"
  function_name = module.platform_secret_rotation.function_name
  principal     = "secretsmanager.amazonaws.com"
  source_arn    = aws_secretsmanager_secret.platform[each.key].arn
}

resource "aws_secretsmanager_secret_rotation" "django" {
  count = var.django_secret_rotation_days == null ? 0 : 1

  secret_id           = aws_secretsmanager_secret.platform["django"].id
  rotation_lambda_arn = module.platform_secret_rotation.function_arn

  rotation_rules {
    automatically_after_days = var.django_secret_rotation_days
  }

  lifecycle {
    # Portal UI owns schedule overrides after initial creation (#3032).
    ignore_changes = [rotation_rules]
  }

  depends_on = [aws_lambda_permission.platform_secret_rotation, aws_secretsmanager_secret_version.django]
}

resource "aws_secretsmanager_secret_rotation" "guacamole_json_auth" {
  secret_id           = aws_secretsmanager_secret.platform["guacamole-json-auth"].id
  rotation_lambda_arn = module.platform_secret_rotation.function_arn

  rotation_rules {
    automatically_after_days = 30
  }

  depends_on = [aws_lambda_permission.platform_secret_rotation, aws_secretsmanager_secret_version.guacamole_json_auth]
}
