# Settings for prod and for deploys from GitHub (ADR-0026). Every default leaves an existing
# stack exactly as it was; infra/envs/dev and infra/envs/prod set them.

variable "permissions_boundary" {
  description = <<-EOT
    Name of the IAM policy every role of this module wears as its permissions boundary (made by
    infra/bootstrap: "aref-workload-boundary"). A boundary is a ceiling: whatever a role's own
    policy says, it can never do more than the boundary allows. "" (default): no boundary.
  EOT
  type        = string
  default     = ""
}

variable "pipeline_build_enabled" {
  description = <<-EOT
    true (dev): this environment has its own ECR repository and CodeBuild project, and builds
    the pipeline image. false (prod): neither exists; pipeline_image_uri names the image to run.
  EOT
  type        = bool
  default     = true
}

variable "pipeline_image_uri" {
  description = <<-EOT
    The full image the pipeline Lambda runs, pinned by digest:
    <account>.dkr.ecr.<region>.amazonaws.com/<repository>@sha256:<64 hex>. Prod sets it to the
    image dev built and tested. "" (default): this environment's own repository and pipeline_image_tag.
  EOT
  type        = string
  default     = ""
  validation {
    condition     = var.pipeline_image_uri == "" || can(regex("^[0-9]{12}[.]dkr[.]ecr[.][a-z0-9-]+[.]amazonaws[.]com/[a-z0-9._/-]+@sha256:[0-9a-f]{64}$", var.pipeline_image_uri))
    error_message = "pipeline_image_uri: \"\" or <account>.dkr.ecr.<region>.amazonaws.com/<repository>@sha256:<64 hex>."
  }
}

variable "ecr_pull_extra_names" {
  description = <<-EOT
    Other environments whose Lambda functions may pull images from this environment's
    repository, e.g. ["aref-prod"] in dev. [] (default): only this environment's own functions.
  EOT
  type        = list(string)
  default     = []
}

variable "ecr_keep_tag_prefix" {
  description = <<-EOT
    Images with a tag starting with this (e.g. "release-") are kept even when the "last 5 images"
    rule would expire them, because prod runs them. "" (default): no such rule.
  EOT
  type        = string
  default     = ""
}

variable "service_image_tag" {
  description = <<-EOT
    Dev: the tag of the agent service image (ADR-0029) in this environment's own repository, as
    deploy.yml built it. Set, the API calls the service function; "" (default): the zip chat function.
  EOT
  type        = string
  default     = ""
}

variable "service_image_uri" {
  description = <<-EOT
    Prod: the agent service image dev built and smoke tested, pinned by digest:
    <account>.dkr.ecr.<region>.amazonaws.com/<repository>@sha256:<64 hex>. "" (default): none.
  EOT
  type        = string
  default     = ""
  validation {
    condition     = var.service_image_uri == "" || can(regex("^[0-9]{12}[.]dkr[.]ecr[.][a-z0-9-]+[.]amazonaws[.]com/[a-z0-9._/-]+@sha256:[0-9a-f]{64}$", var.service_image_uri))
    error_message = "service_image_uri: \"\" or <account>.dkr.ecr.<region>.amazonaws.com/<repository>@sha256:<64 hex>."
  }
}
