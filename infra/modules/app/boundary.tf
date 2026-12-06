# Every role of this module can wear one permissions boundary (var.permissions_boundary,
# ADR-0026). The deploy role from GitHub may create or change a role only if it wears this
# boundary, so even a bad commit cannot hand a Lambda more than the boundary allows.
locals {
  boundary_arn = (var.permissions_boundary == "" ? null
  : "arn:aws:iam::${local.account_id}:policy/${var.permissions_boundary}")
}
