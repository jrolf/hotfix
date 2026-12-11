"""Deploy `site/` assets to the `hotfixcoder.com` S3 + CloudFront distribution.

Uploads `index.html`, `install.sh`, `install.ps1`, `uninstall.sh`, `uninstall.ps1`, and `version.json` with explicit
`Content-Type` and `Cache-Control` headers, creates a CloudFront invalidation, and can
attach the `hotfixcoder.com` / `www.hotfixcoder.com` aliases once the `us-east-1`
ACM certificate reaches `ISSUED` status.
"""

import argparse
from pathlib import Path
import time


DEFAULT_BUCKET = "hotfixcoder-com-www-prod"
DEFAULT_DISTRIBUTION_ID = "E2RBLODNTGJRQF"
DEFAULT_CERT_ARN = "arn:aws:acm:us-east-1:590183695003:certificate/a626eddc-96f4-44ab-8f08-a3b38fd890e0"
SITE_FILES = (
    ("index.html", "text/html; charset=utf-8", "public, max-age=300"),
    ("benchmarks.html", "text/html; charset=utf-8", "public, max-age=300"),
    ("architecture.html", "text/html; charset=utf-8", "public, max-age=300"),
    ("docs.html", "text/html; charset=utf-8", "public, max-age=300"),
    ("styles.css", "text/css; charset=utf-8", "public, max-age=300"),
    ("data/benchmarks-ui.js", "application/javascript; charset=utf-8", "public, max-age=300"),
    ("data/sage50_v1_matrix.json", "application/json; charset=utf-8", "public, max-age=300"),
    ("data/sage50_v1_matrix.csv", "text/csv; charset=utf-8", "public, max-age=300"),
    ("install.sh", "text/plain; charset=utf-8", "public, max-age=300"),
    ("install.ps1", "text/plain; charset=utf-8", "public, max-age=300"),
    ("uninstall.sh", "text/plain; charset=utf-8", "public, max-age=300"),
    ("uninstall.ps1", "text/plain; charset=utf-8", "public, max-age=300"),
    ("version.json", "application/json; charset=utf-8", "public, max-age=300"),
)

INVALIDATION_PATHS = (
    "/",
    "/index.html",
    "/benchmarks.html",
    "/architecture.html",
    "/docs.html",
    "/styles.css",
    "/data/benchmarks-ui.js",
    "/data/sage50_v1_matrix.json",
    "/data/sage50_v1_matrix.csv",
    "/install.sh",
    "/install.ps1",
    "/uninstall.sh",
    "/uninstall.ps1",
    "/version.json",
)


def repo_root():
    """Return the absolute Path to `repos/hotfix`."""
    return Path(__file__).resolve().parent.parent


def upload_site_assets(site_dir, bucket=DEFAULT_BUCKET):
    """Upload `site/` files to `bucket` with per-file `Content-Type` and `Cache-Control`."""
    import boto3

    s3 = boto3.client("s3", region_name="us-east-1")
    uploaded = []
    for filename, content_type, cache_control in SITE_FILES:
        path = Path(site_dir) / filename
        s3.put_object(
            Bucket=bucket,
            Key=filename,
            Body=path.read_bytes(),
            ContentType=content_type,
            CacheControl=cache_control,
        )
        uploaded.append(filename)
    return uploaded


def invalidate_distribution(distribution_id=DEFAULT_DISTRIBUTION_ID):
    """Create a CloudFront invalidation for all `site/` paths."""
    import boto3

    cf = boto3.client("cloudfront")
    resp = cf.create_invalidation(
        DistributionId=distribution_id,
        InvalidationBatch={
            "Paths": {"Quantity": len(INVALIDATION_PATHS), "Items": list(INVALIDATION_PATHS)},
            "CallerReference": "hotfixcoder-deploy-%d" % int(time.time()),
        },
    )
    return resp["Invalidation"]["Id"]


def attach_custom_domain(distribution_id=DEFAULT_DISTRIBUTION_ID, cert_arn=DEFAULT_CERT_ARN):
    """Attach `hotfixcoder.com` and `www.hotfixcoder.com` + `cert_arn` once ACM is `ISSUED`."""
    import boto3

    acm = boto3.client("acm", region_name="us-east-1")
    status = acm.describe_certificate(CertificateArn=cert_arn)["Certificate"].get("Status")
    if status != "ISSUED":
        raise RuntimeError("ACM certificate is %s (must be ISSUED before attaching aliases)." % status)

    cf = boto3.client("cloudfront")
    current = cf.get_distribution_config(Id=distribution_id)
    etag = current["ETag"]
    cfg = current["DistributionConfig"]
    cfg["Aliases"] = {"Quantity": 2, "Items": ["hotfixcoder.com", "www.hotfixcoder.com"]}
    cfg["ViewerCertificate"] = {
        "ACMCertificateArn": cert_arn,
        "SSLSupportMethod": "sni-only",
        "MinimumProtocolVersion": "TLSv1.2_2021",
    }
    cf.update_distribution(Id=distribution_id, DistributionConfig=cfg, IfMatch=etag)
    return ["hotfixcoder.com", "www.hotfixcoder.com"]


def main(argv=None):
    """CLI entrypoint for deploying `site/` to S3 + CloudFront."""
    parser = argparse.ArgumentParser(description="Deploy site/ to hotfixcoder.com S3 + CloudFront.")
    parser.add_argument("--bucket", default=DEFAULT_BUCKET)
    parser.add_argument("--distribution-id", default=DEFAULT_DISTRIBUTION_ID)
    parser.add_argument("--cert-arn", default=DEFAULT_CERT_ARN)
    parser.add_argument("--attach-domain", action="store_true", help="Attach hotfixcoder.com + ACM cert once ISSUED.")
    args = parser.parse_args(argv)

    uploaded = upload_site_assets(repo_root() / "site", bucket=args.bucket)
    inv_id = invalidate_distribution(distribution_id=args.distribution_id)
    print("Uploaded %s to s3://%s (invalidation %s)" % (", ".join(uploaded), args.bucket, inv_id))
    if args.attach_domain:
        aliases = attach_custom_domain(distribution_id=args.distribution_id, cert_arn=args.cert_arn)
        print("Attached aliases: %s" % ", ".join(aliases))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
