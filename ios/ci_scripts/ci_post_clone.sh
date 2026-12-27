#!/bin/bash
set -euo pipefail
# Workflow variables reach these scripts, not build settings, so every action needs the generated file.
"$(dirname "$0")/oidc_config.sh" write
[[ "${CI_XCODEBUILD_ACTION:-}" == archive ]] || exit 0
cd "$(dirname "$0")/.."
[[ "${CI_BRANCH:-}" == main ]] || { echo "Cloud delivery archives require main." >&2; exit 1; }

# The project is checked in. Update only its build number in Cloud’s checkout.
python3 - <<'PY'
import json, os, re
from pathlib import Path

config = json.loads(Path("cloud.json").read_text())
number = os.environ.get("CI_BUILD_NUMBER", "")
if not re.fullmatch(r"[1-9][0-9]{0,3}", number) or int(number) < config["minimumBuildNumber"]:
    raise SystemExit(f"Set the Cloud build number above all existing uploads (minimum {config['minimumBuildNumber']}).")
project = Path(config["project"]) / "project.pbxproj"
content, count = re.subn(r"(?m)^(\s*CURRENT_PROJECT_VERSION = )1;$", rf"\g<1>{number};", project.read_text())
if count != 2:
    raise SystemExit("Expected Debug and Release build defaults in the checked-in project.")
project.write_text(content)
PY
