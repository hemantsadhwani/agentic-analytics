# The role: SSM (to watch it without SSH), write ONE results prefix, read its inputs and the adapters.
data "aws_iam_policy_document" "ec2_assume" {
  statement {
    actions = ["sts:AssumeRole"]
    principals {
      type        = "Service"
      identifiers = ["ec2.amazonaws.com"]
    }
  }
}

resource "aws_iam_role" "box" {
  name               = "${local.name}-box"
  assume_role_policy = data.aws_iam_policy_document.ec2_assume.json
}

resource "aws_iam_role_policy_attachment" "ssm" {
  role       = aws_iam_role.box.name
  policy_arn = "arn:aws:iam::aws:policy/AmazonSSMManagedInstanceCore"
}

data "aws_iam_policy_document" "box" {
  statement {
    sid       = "WriteResults"
    actions   = ["s3:PutObject"]
    resources = ["arn:aws:s3:::${local.bucket}/evidence/vllm/*"]
  }
  statement {
    sid     = "ReadInputsAdaptersAndOrders" # control/ = the G3 order and the sealed file, sent only then
    actions = ["s3:GetObject"]
    resources = [
      "arn:aws:s3:::${local.bucket}/${local.inputs}/*",
      "arn:aws:s3:::${local.bucket}/${local.adapters}/*",
      "arn:aws:s3:::${local.bucket}/${local.run_prefix}/control/*",
    ]
  }
  statement {
    sid       = "ListInputsAndAdapters" # `aws s3 cp --recursive` lists first
    actions   = ["s3:ListBucket"]
    resources = ["arn:aws:s3:::${local.bucket}"]
    condition {
      test     = "StringLike"
      variable = "s3:prefix"
      values   = ["${local.inputs}/*", "${local.adapters}/*"]
    }
  }
}

resource "aws_iam_role_policy" "box" {
  name   = "least-privilege"
  role   = aws_iam_role.box.id
  policy = data.aws_iam_policy_document.box.json
}

resource "aws_iam_instance_profile" "box" {
  name = "${local.name}-box"
  role = aws_iam_role.box.name
}

# Inputs: the files the box runs, written next to where its results will land.
resource "aws_s3_object" "inputs" {
  for_each = merge({
    "run.sh"             = "${path.module}/run.sh"
    "quantise_w4a16.py"  = "${path.module}/quantise_w4a16.py"
    "merge_lora.py"      = "${path.module}/merge_lora.py"
    "bench_prompts.json" = "${path.module}/bench_prompts.json"
    "bench.py"           = "${path.module}/../../finetuning/reader/bench.py"
    }, var.adapters == "" ? {} : {
    # python infra/finetune_evidence/pack_bundle.py first (arms.py + light deps + dev questions)
    "reader_bundle.tgz" = "${path.module}/build/reader_bundle.tgz"
  })
  bucket = local.bucket
  key    = "${local.inputs}/${each.key}"
  source = each.value
  etag   = filemd5(each.value)
}

resource "aws_instance" "box" {
  ami                                  = var.ami_id
  instance_type                        = var.instance_type
  subnet_id                            = aws_subnet.public.id
  vpc_security_group_ids               = [aws_security_group.box.id]
  associate_public_ip_address          = true
  iam_instance_profile                 = aws_iam_instance_profile.box.name
  instance_initiated_shutdown_behavior = "terminate" # power-off = gone; the hard stop cannot leave a bill

  metadata_options {
    http_tokens = "required" # IMDSv2 only
  }

  root_block_device {
    volume_type           = "gp3"
    volume_size           = 120
    encrypted             = true
    delete_on_termination = true
  }

  user_data = templatefile("${path.module}/user_data.sh.tftpl", {
    max_minutes    = var.max_minutes
    region         = var.region
    bucket         = local.bucket
    run_prefix     = local.run_prefix
    inputs         = local.inputs
    model_id       = var.model_id
    model_revision = var.model_revision
    modes          = local.modes
    adapters       = var.adapters
    concurrency    = var.concurrency
  })
  user_data_replace_on_change = true

  tags       = { Name = local.name }
  depends_on = [aws_s3_object.inputs, aws_iam_role_policy.box, aws_route_table_association.public]
}
