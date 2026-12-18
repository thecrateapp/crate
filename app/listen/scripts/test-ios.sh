#!/usr/bin/env bash
# Runs the iOS XCTest suite on an iPhone 13 simulator with the newest installed iOS 18 runtime.
# Requires the Capacitor bundle to be synced and the pods to be installed.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
IOS_DIR="$ROOT/ios/App"
DEVICE_TYPE="com.apple.CoreSimulator.SimDeviceType.iPhone-13"
RUNTIME_MAJOR="${CRATE_IOS_TEST_RUNTIME_MAJOR:-18}"

runtime_id="$(
  xcrun simctl list runtimes --json | python3 -c '
import json, sys
major = sys.argv[1]
runtimes = [
    r for r in json.load(sys.stdin)["runtimes"]
    if r.get("isAvailable") and r.get("platform") == "iOS" and r["version"].split(".")[0] == major
]
runtimes.sort(key=lambda r: [int(p) for p in r["version"].split(".")])
print(runtimes[-1]["identifier"] if runtimes else "")
' "$RUNTIME_MAJOR"
)"
if [[ -z "$runtime_id" ]]; then
  echo "No available iOS $RUNTIME_MAJOR simulator runtime" >&2
  exit 1
fi

runtime_version="${runtime_id##*.iOS-}"
device_name="Crate iPhone 13 iOS ${runtime_version//-/.}"
device_id="$(
  xcrun simctl list devices --json | python3 -c '
import json, sys
runtime, name = sys.argv[1], sys.argv[2]
for device in json.load(sys.stdin)["devices"].get(runtime, []):
    if device["name"] == name and device.get("isAvailable"):
        print(device["udid"])
        break
' "$runtime_id" "$device_name"
)"
if [[ -z "$device_id" ]]; then
  device_id="$(xcrun simctl create "$device_name" "$DEVICE_TYPE" "$runtime_id")"
fi
echo "Testing on $device_name ($device_id)"

# Ad-hoc signing: the simulator Keychain rejects unsigned apps.
cd "$IOS_DIR"
xcodebuild test \
  -workspace App.xcworkspace \
  -scheme App \
  -configuration Debug \
  -destination "id=$device_id" \
  CODE_SIGN_IDENTITY=- \
  CODE_SIGN_STYLE=Manual \
  DEVELOPMENT_TEAM= \
  PROVISIONING_PROFILE_SPECIFIER= \
  "$@"
