"""Deploy `site/` assets to the `hotfixcoder.com` S3 + CloudFront distribution.

Uploads the public pages, crawl files, brand assets, and installers with explicit
`Content-Type` and `Cache-Control` headers. It also keeps the distribution's
security headers, www-to-apex redirect, and HTML 404 in place, then creates a
CloudFront invalidation. `--attach-domain` can attach the hostnames once the
`us-east-1` ACM certificate reaches `ISSUED` status.
"""

import argparse
from pathlib import Path
import time


DEFAULT_BUCKET = "hotfixcoder-com-www-prod"
DEFAULT_DISTRIBUTION_ID = "E2RBLODNTGJRQF"
DEFAULT_CERT_ARN = "arn:aws:acm:us-east-1:590183695003:certificate/a626eddc-96f4-44ab-8f08-a3b38fd890e0"
HEADERS_POLICY_NAME = "hotfixcoder-www-security-headers"
REDIRECT_FUNCTION_NAME = "hotfixcoder-www-canonical-host"
CANONICAL_HOST = "hotfixcoder.com"
ALTERNATE_HOST = "www.hotfixcoder.com"
# Icons and the share card are addressed by stable names. CloudFront invalidation
# clears the edge copy on each deploy, so a long browser lifetime is safe.
LONG_CACHE = "public, max-age=86400"
SITE_FILES = (
    ("index.html", "text/html; charset=utf-8", "public, max-age=300"),
    ("benchmarks.html", "text/html; charset=utf-8", "public, max-age=300"),
    ("architecture.html", "text/html; charset=utf-8", "public, max-age=300"),
    ("docs.html", "text/html; charset=utf-8", "public, max-age=300"),
    ("404.html", "text/html; charset=utf-8", "public, max-age=300"),
    ("robots.txt", "text/plain; charset=utf-8", "public, max-age=300"),
    ("sitemap.xml", "application/xml; charset=utf-8", "public, max-age=300"),
    ("site.webmanifest", "application/json; charset=utf-8", "public, max-age=300"),
    ("favicon.svg", "image/svg+xml", LONG_CACHE),
    ("favicon.ico", "image/x-icon", LONG_CACHE),
    ("apple-touch-icon.png", "image/png", LONG_CACHE),
    ("og-image.png", "image/png", LONG_CACHE),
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
    "/404.html",
    "/robots.txt",
    "/sitemap.xml",
    "/site.webmanifest",
    "/favicon.svg",
    "/favicon.ico",
    "/apple-touch-icon.png",
    "/og-image.png",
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


REDIRECT_FUNCTION_CODE = """
function handler(event) {
    var request = event.request;
    var host = request.headers.host.value;
    if (host === "%s") {
        var parts = [];
        var qs = request.querystring;
        for (var key in qs) {
            if (qs[key].multiValue) {
                for (var i = 0; i < qs[key].multiValue.length; i++) {
                    parts.push(key + "=" + qs[key].multiValue[i].value);
                }
            } else {
                parts.push(key + "=" + qs[key].value);
            }
        }
        var target = "https://%s" + request.uri;
        if (parts.length > 0) {
            target += "?" + parts.join("&");
        }
        return {
            statusCode: 301,
            statusDescription: "Moved Permanently",
            headers: { location: { value: target } }
        };
    }
    return request;
}
""".strip() % (ALTERNATE_HOST, CANONICAL_HOST)

CUSTOM_ERRORS = {
    "Quantity": 2,
    "Items": [
        {
            "ErrorCode": 403,
            "ResponsePagePath": "/404.html",
            "ResponseCode": "404",
            "ErrorCachingMinTTL": 60,
        },
        {
            "ErrorCode": 404,
            "ResponsePagePath": "/404.html",
            "ResponseCode": "404",
            "ErrorCachingMinTTL": 60,
        },
    ],
}


def _find_headers_policy(cloudfront):
    """Return the id of the named response headers policy, or None."""
    marker = None
    while True:
        request = {"Type": "custom", "MaxItems": "100"}
        if marker:
            request["Marker"] = marker
        page = cloudfront.list_response_headers_policies(**request)
        policy_list = page.get("ResponseHeadersPolicyList", {})
        for item in policy_list.get("Items", []):
            policy = item.get("ResponseHeadersPolicy", {})
            name = policy.get("ResponseHeadersPolicyConfig", {}).get("Name")
            if name == HEADERS_POLICY_NAME:
                return policy["Id"]
        marker = policy_list.get("NextMarker")
        if not marker:
            return None


def ensure_headers_policy(cloudfront):
    """Create or reuse HSTS, nosniff, frame denial, and the referrer policy."""
    existing = _find_headers_policy(cloudfront)
    if existing:
        return existing
    response = cloudfront.create_response_headers_policy(
        ResponseHeadersPolicyConfig={
            "Name": HEADERS_POLICY_NAME,
            "Comment": "hotfixcoder.com security headers",
            "SecurityHeadersConfig": {
                "StrictTransportSecurity": {
                    "Override": True,
                    "IncludeSubdomains": True,
                    "Preload": False,
                    "AccessControlMaxAgeSec": 31536000,
                },
                "ContentTypeOptions": {"Override": True},
                "FrameOptions": {"Override": True, "FrameOption": "DENY"},
                "ReferrerPolicy": {
                    "Override": True,
                    "ReferrerPolicy": "strict-origin-when-cross-origin",
                },
            },
        }
    )
    return response["ResponseHeadersPolicy"]["Id"]


def _find_function(cloudfront):
    """Return True when the redirect function exists in either stage."""
    for stage in ("LIVE", "DEVELOPMENT"):
        marker = None
        while True:
            request = {"Stage": stage, "MaxItems": "100"}
            if marker:
                request["Marker"] = marker
            page = cloudfront.list_functions(**request)
            function_list = page.get("FunctionList", {})
            for item in function_list.get("Items", []):
                if item.get("Name") == REDIRECT_FUNCTION_NAME:
                    return True
            marker = function_list.get("NextMarker")
            if not marker:
                break
    return False


def ensure_redirect_function(cloudfront):
    """Publish the viewer-request 301 from www to the apex and return its ARN."""
    import boto3

    code = REDIRECT_FUNCTION_CODE.encode("utf-8")
    config = {
        "Comment": "Redirect www.hotfixcoder.com to hotfixcoder.com",
        "Runtime": "cloudfront-js-2.0",
    }
    if _find_function(cloudfront):
        described = cloudfront.describe_function(Name=REDIRECT_FUNCTION_NAME)
        cloudfront.update_function(
            Name=REDIRECT_FUNCTION_NAME,
            FunctionConfig=config,
            FunctionCode=code,
            IfMatch=described["ETag"],
        )
    else:
        cloudfront.create_function(
            Name=REDIRECT_FUNCTION_NAME,
            FunctionConfig=config,
            FunctionCode=code,
        )
    unpublished = cloudfront.describe_function(Name=REDIRECT_FUNCTION_NAME)
    cloudfront.publish_function(Name=REDIRECT_FUNCTION_NAME, IfMatch=unpublished["ETag"])
    account = boto3.client("sts").get_caller_identity()["Account"]
    return "arn:aws:cloudfront::%s:function/%s" % (account, REDIRECT_FUNCTION_NAME)


def configure_edge(distribution_id=DEFAULT_DISTRIBUTION_ID):
    """Attach the headers, www redirect, and HTML 404 without touching the certificate."""
    import boto3

    cloudfront = boto3.client("cloudfront")
    policy_id = ensure_headers_policy(cloudfront)
    function_arn = ensure_redirect_function(cloudfront)
    current = cloudfront.get_distribution_config(Id=distribution_id)
    config = current["DistributionConfig"]
    behavior = config["DefaultCacheBehavior"]
    associations = {
        "Quantity": 1,
        "Items": [{"FunctionARN": function_arn, "EventType": "viewer-request"}],
    }
    current_items = behavior.get("FunctionAssociations", {}).get("Items") or []
    current_errors = config.get("CustomErrorResponses", {}).get("Items") or []
    expected_errors = [(403, "/404.html", "404", 60), (404, "/404.html", "404", 60)]
    actual_errors = sorted(
        (
            int(item.get("ErrorCode")),
            item.get("ResponsePagePath"),
            str(item.get("ResponseCode")),
            int(item.get("ErrorCachingMinTTL")),
        )
        for item in current_errors
    )
    already = (
        behavior.get("ResponseHeadersPolicyId") == policy_id
        and len(current_items) == 1
        and current_items[0].get("FunctionARN") == function_arn
        and current_items[0].get("EventType") == "viewer-request"
        and actual_errors == expected_errors
    )
    if already:
        return False
    behavior["ResponseHeadersPolicyId"] = policy_id
    behavior["FunctionAssociations"] = associations
    config["CustomErrorResponses"] = CUSTOM_ERRORS
    cloudfront.update_distribution(
        Id=distribution_id,
        DistributionConfig=config,
        IfMatch=current["ETag"],
    )
    return True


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

    from validate_site_seo import validate

    errors = validate(repo_root() / "site")
    if errors:
        print("SEO validation failed:")
        for item in errors:
            print(" -", item)
        return 1

    uploaded = upload_site_assets(repo_root() / "site", bucket=args.bucket)
    edge_changed = configure_edge(distribution_id=args.distribution_id)
    inv_id = invalidate_distribution(distribution_id=args.distribution_id)
    print("Uploaded %s to s3://%s (invalidation %s)" % (", ".join(uploaded), args.bucket, inv_id))
    if edge_changed:
        print("Updated CloudFront headers, www redirect, and custom 404.")
    else:
        print("CloudFront headers, www redirect, and custom 404 already match.")
    if args.attach_domain:
        aliases = attach_custom_domain(distribution_id=args.distribution_id, cert_arn=args.cert_arn)
        print("Attached aliases: %s" % ", ".join(aliases))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
