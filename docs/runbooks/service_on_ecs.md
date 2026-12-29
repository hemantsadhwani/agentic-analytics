# Runbook: run the agent service on ECS Fargate (ADR-0029)

Apply, evidence, destroy. About 30 minutes end to end; cost well under a dollar. Profile `agentic`,
ap-south-1. Never the default profile, never the default VPC (both are the trading bot's).

```bash
export AWS_PROFILE=agentic AWS_REGION=ap-south-1 MSYS_NO_PATHCONV=1
TF=terraform          # 1.9+; on Hemant's Windows: C:/Users/Hemant/tools/terraform-1.17.3/terraform.exe
DEV="-var auth_issuer=$(aws lambda get-function-configuration --function-name aref-dev-service \
       --query Environment.Variables.AUTH_ISSUER --output text) \
     -var auth_client_id=$(aws lambda get-function-configuration --function-name aref-dev-service \
       --query Environment.Variables.AUTH_CLIENT_ID --output text)"

# 1. Network, ALB, CloudFront, ECR, CodeBuild. No task yet (image_tag empty).
$TF -chdir=infra/service_evidence init
$TF -chdir=infra/service_evidence apply $DEV

# 2. The image: pin wheels (only when dependencies change), package, build in CodeBuild.
python infra/linux_deps.py service --check --write      # 69 arm64 wheels, all must say ok
python infra/package_service_source.py                  # one Titan call; prints IMAGE_TAG=...
aws s3 cp infra/build/service_source.zip "s3://$($TF -chdir=infra/service_evidence output -raw build_bucket)/build/service_source.zip"
aws codebuild start-build --project-name aref-svc-image \
  --environment-variables-override name=IMAGE_TAG,value=<IMAGE_TAG>,type=PLAINTEXT
# The build starts the image, checks /healthz and the OpenAPI paths, and only then pushes.

# 3. Start the task, wait for steady state.
$TF -chdir=infra/service_evidence apply $DEV -var image_tag=<IMAGE_TAG>
aws ecs wait services-stable --cluster aref-svc --services aref-svc

# 4. Evidence (copy results into docs/evidence/service_on_ecs.md).
U=$($TF -chdir=infra/service_evidence output -raw url)
curl -s $U/healthz; curl -s $U/api/health; curl -s -o /dev/null -w '%{http_code}\n' $U/docs
curl -s -X POST $U/api/ask -H 'content-type: application/json' -d '{"question":"What were internet sales in Canada in 2013?"}'
curl -s -N -X POST $U/api/ask/stream -H 'content-type: application/json' -d '{"question":"What were total sales in 2012?"}'
curl -s -w ' %{http_code}\n' $U/api/me/threads                   # 401
aws ecr describe-image-scan-findings --repository-name aref-svc-service --image-id imageTag=<IMAGE_TAG> \
  --query imageScanFindings.findingSeverityCounts

# 5. Destroy. Everything goes, including the ECR images and the secret (no recovery window).
$TF -chdir=infra/service_evidence destroy $DEV -var image_tag=<IMAGE_TAG>
```

If the task never turns healthy, the deployment circuit breaker rolls it back; read
`/ecs/aref-svc` in CloudWatch Logs. The usual causes: the image tag is wrong (ECR tags are
immutable, so rebuild under a new tag), or the task cannot reach the internet (it needs its
public IP: this stack has no NAT gateway by design).
