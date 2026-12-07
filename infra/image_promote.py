"""Find, then release, the forecast pipeline image: one build, used by dev and then prod.

    python infra/image_promote.py find --repository aref-dev-pipeline --tag 1a2b3c4-0123456789
    python infra/image_promote.py release --repository aref-dev-pipeline --tag T --release-tag release-<sha>
    python infra/image_promote.py resolve --repository aref-dev-pipeline --tag release-<sha>

``find``: the tag from ``infra/package_pipeline_source.py`` is ``<commit>-<content hash>``. If an
image built from the same content is already in ECR (under any commit), print its tag and
``build=false``: the source did not change, so the image is not built again. Otherwise print the
new tag and ``build=true``. With ``--missing-ok`` and no such repository yet (the first deploy
creates it), print ``tag=`` (empty), ``build=false`` and ``repository=missing``: nothing to build
into, and an empty tag keeps that environment as it was.

``release``: look up the image's digest, add a second tag ``release-...`` to the SAME image (the
manifest is copied byte for byte, so the digest does not change), and print
``image_uri=<repository uri>@sha256:...``. Prod's pipeline Lambda is given that digest, so
it runs exactly the bytes dev ran. The release tag also keeps the image: the repository's
lifecycle rule never expires ``release-*`` images (``ecr_keep_tag_prefix``), and a Lambda whose
image is deleted goes to the Failed state.

``resolve``: print ``image_uri=<repository uri>@sha256:...`` for a tag, changing nothing. The
promote workflow uses it to turn the release tag a person typed into the digest prod will run;
a tag with no image stops the promotion.

Output lines are ``key=value``, ready for ``>> "$GITHUB_OUTPUT"``. Needs boto3 and AWS
credentials (the deploy role in CI). Rights used: ecr:DescribeRepositories, DescribeImages,
BatchGetImage, PutImage on the one repository.
"""

from __future__ import annotations

import argparse
import sys
from typing import Any

MANIFEST_TYPES = [
    "application/vnd.docker.distribution.manifest.v2+json",
    "application/vnd.oci.image.manifest.v1+json",
    "application/vnd.docker.distribution.manifest.list.v2+json",
    "application/vnd.oci.image.index.v1+json",
]


def content_part(tag: str) -> str:
    """``1a2b3c4-0123456789`` -> ``0123456789`` (the source content hash)."""
    head, sep, content = tag.rpartition("-")
    if not sep or not head or not content:
        raise SystemExit(f"tag {tag!r} is not <commit>-<content hash>")
    return content


def find_tag(ecr: Any, repository: str, tag: str) -> tuple[str, bool]:
    """Return (tag to use, build needed). Reuses the newest image whose tag has the same
    content hash; ``latest`` and ``release-*`` tags are never picked."""
    content = content_part(tag)
    best: tuple[Any, str] | None = None
    for page in ecr.get_paginator("describe_images").paginate(
            repositoryName=repository, filter={"tagStatus": "TAGGED"}):
        for img in page.get("imageDetails", []):
            for t in img.get("imageTags", []):
                if t == "latest" or t.startswith("release-") or not t.endswith(f"-{content}"):
                    continue
                pushed = img.get("imagePushedAt")
                if best is None or (pushed is not None and pushed > best[0]):
                    best = (pushed, t)
    if best is not None:
        return best[1], False
    return tag, True


def resolve(ecr: Any, repository: str, tag: str) -> dict[str, str]:
    """The digest of the image tagged ``tag``, and its pinned URI. Stops if there is none."""
    repo_uri = ecr.describe_repositories(repositoryNames=[repository])["repositories"][0]["repositoryUri"]
    try:
        details = ecr.describe_images(repositoryName=repository, imageIds=[{"imageTag": tag}])["imageDetails"]
    except ecr.exceptions.ImageNotFoundException:
        details = []
    if not details:
        raise SystemExit(f"no image {repository}:{tag}")
    digest = details[0]["imageDigest"]
    return {"digest": digest, "image_uri": f"{repo_uri}@{digest}"}


def release(ecr: Any, repository: str, tag: str, release_tag: str) -> dict[str, str]:
    """Tag the image ``tag`` also as ``release_tag``; return its digest and pinned URI."""
    found = resolve(ecr, repository, tag)
    digest = found["digest"]
    got = ecr.batch_get_image(repositoryName=repository, imageIds=[{"imageDigest": digest}],
                              acceptedMediaTypes=MANIFEST_TYPES)
    if not got.get("images"):
        raise SystemExit(f"could not read the manifest of {repository}@{digest}: {got.get('failures')}")
    image = got["images"][0]
    kwargs = {"repositoryName": repository, "imageManifest": image["imageManifest"],
              "imageTag": release_tag, "imageDigest": digest}
    if image.get("imageManifestMediaType"):
        kwargs["imageManifestMediaType"] = image["imageManifestMediaType"]
    try:
        ecr.put_image(**kwargs)
        note = "tagged"
    except ecr.exceptions.ImageAlreadyExistsException:
        note = "already tagged"  # a re-run of the same commit: nothing to do
    return {**found, "release_tag": release_tag, "note": note}


def main(argv: list[str] | None = None, ecr: Any = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    f = sub.add_parser("find", help="reuse an image with the same content, or say build=true")
    f.add_argument("--repository", required=True)
    f.add_argument("--tag", required=True, help="the tag package_*_source.py printed")
    f.add_argument("--missing-ok", action="store_true",
                   help="no repository yet: print an empty tag and build=false instead of failing")
    r = sub.add_parser("release", help="tag the image release-..., print its digest URI")
    r.add_argument("--repository", required=True)
    r.add_argument("--tag", required=True)
    r.add_argument("--release-tag", required=True)
    v = sub.add_parser("resolve", help="print the digest URI of a tag; stop if there is none")
    v.add_argument("--repository", required=True)
    v.add_argument("--tag", required=True)
    args = ap.parse_args(argv)
    if ecr is None:
        import boto3  # only here: the tests pass a stub, and the module imports without boto3
        ecr = boto3.client("ecr")
    if args.cmd == "find":
        missing = getattr(ecr.exceptions, "RepositoryNotFoundException", None)
        try:
            tag, build = find_tag(ecr, args.repository, args.tag)
        except Exception as e:
            if not (args.missing_ok and missing is not None and isinstance(e, missing)):
                raise
            print("tag=")
            print("build=false")
            print("repository=missing")
            return 0
        print(f"tag={tag}")
        print(f"build={'true' if build else 'false'}")
    elif args.cmd == "resolve":
        for k, v in resolve(ecr, args.repository, args.tag).items():
            print(f"{k}={v}")
    else:
        if not args.release_tag.startswith("release-"):
            raise SystemExit("--release-tag must start with release- (the lifecycle rule keeps those)")
        for k, v in release(ecr, args.repository, args.tag, args.release_tag).items():
            print(f"{k}={v}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
