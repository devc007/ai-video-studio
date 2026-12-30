#!/usr/bin/env bash
# Security scans. The same script runs on a laptop and in GitHub Actions.
# Use: ./scripts/scan.sh secrets|dependencies|config|images|third-party
#      ./scripts/scan.sh images takes the version from APP_VERSION (default: dev)
# Policy (block or warn): docs/DEVSECOPS.md
set -euo pipefail
cd "$(dirname "$0")/.."

# A digest is the fingerprint of one exact image. A tag can change, a digest cannot.
GITLEAKS="ghcr.io/gitleaks/gitleaks:v8.30.1@sha256:c00b6bd0aeb3071cbcb79009cb16a60dd9e0a7c60e2be9ab65d25e6bc8abbb7f"
TRIVY="ghcr.io/aquasecurity/trivy:0.77.0@sha256:6c905f47039ccead7e05e9c452b9a880e02d5a410d7eb6b70fa71fd9f7f54a36"
PYTHON="python:3.12-slim"
PIP_AUDIT="pip-audit==2.10.1"

warn() { # Shows a message that does not stop the pipeline
  if [ -n "${GITHUB_ACTIONS:-}" ]; then echo "::warning::$*"; else echo "WARNING: $*"; fi
}
work="$(mktemp -d)"
trap 'rm -rf "$work"' EXIT
trivy() { # No Docker socket: with it, the scanner could control the full computer
  docker run --rm -v "$PWD:/src:ro" -v "$work:/work:ro" -v ai-video-studio-trivy-cache:/root/.cache "$TRIVY" "$@"
}

export_image() { # Writes a local image to a file that the scanner can read
  docker save "$1" -o "$work/image.tar"
  chmod 755 "$work"; chmod 644 "$work/image.tar"
}

count() { # Different vulnerabilities in a Trivy JSON report
  python3 -c 'import json, sys
report = json.load(open(sys.argv[1]))
print(len({v["VulnerabilityID"] for r in report.get("Results") or [] for v in r.get("Vulnerabilities") or []}))' "$1"
}

case "${1:-}" in
  secrets)
    # BLOCK. The full history, because a deleted secret is still in an old commit.
    docker run --rm --network none --user "$(id -u):$(id -g)" -v "$PWD:/repo:ro" "$GITLEAKS" \
      git /repo --redact --no-banner --verbose ;;
  dependencies)
    # BLOCK. Every known vulnerability in a Python package.
    docker run --rm -v "$PWD/app:/app:ro" -w /tmp "$PYTHON" sh -c \
      "pip install -q --root-user-action=ignore --disable-pip-version-check $PIP_AUDIT &&
       pip-audit --no-deps --disable-pip -r /app/requirements.txt -r /app/requirements-dev.txt" ;;
  config)
    # BLOCK for high and critical mistakes in the Dockerfiles, WARN for the others.
    trivy config --quiet --severity LOW,MEDIUM --skip-dirs evidence /src || true
    trivy config --quiet --severity HIGH,CRITICAL --exit-code 1 --ignorefile /src/.trivyignore.yaml /src ;;
  images)
    # BLOCK: high or critical, and a corrected version exists. WARN: no corrected version yet.
    status=0
    for name in app proxy; do
      image="ai-video-studio-$name:${APP_VERSION:-dev}"
      echo "== $image"
      export_image "$image"
      check=(image --quiet --input /work/image.tar --scanners vuln --severity HIGH,CRITICAL
             --ignorefile /src/.trivyignore.yaml)
      trivy "${check[@]}" --ignore-unfixed --exit-code 1 || status=1
      trivy "${check[@]}" --ignore-status fixed --format json > "$work/scan.json"
      open="$(count "$work/scan.json")"
      [ "$open" = 0 ] || warn "$image: $open high or critical vulnerabilities have no corrected version yet"
    done
    exit "$status" ;;
  third-party)
    # WARN. We do not build these images. The fix is a newer version.
    for image in $(sed -n 's/^    image: \([a-z].*\)/\1/p' docker-compose.yml | grep -v '^ai-video-studio'); do
      source=("$image")  # from the registry, or from this computer if it is here already
      if docker image inspect "$image" >/dev/null 2>&1; then export_image "$image"; source=(--input /work/image.tar); fi
      trivy image --quiet --scanners vuln --severity HIGH,CRITICAL --ignore-unfixed --format json "${source[@]}" > "$work/scan.json"
      open="$(count "$work/scan.json")"
      if [ "$open" = 0 ]; then echo "$image: nothing to correct"
      else warn "$image: $open high or critical vulnerabilities have a corrected version"; fi
    done ;;
  *) sed -n 2,5p "$0"; exit 2 ;;
esac
