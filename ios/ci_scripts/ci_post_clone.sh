#!/bin/sh

# Fail this script if any subcommand fails.
set -e

# The default execution directory of this script is the ci_scripts directory.
cd "$CI_PRIMARY_REPOSITORY_PATH"

# Match the SDK used to resolve pubspec.lock.
git clone https://github.com/flutter/flutter.git --depth 1 -b 3.50.3 "$HOME/flutter"
export PATH="$HOME/flutter/bin:$PATH"

# Flutter checks for CocoaPods during iOS configuration.
if ! command -v pod >/dev/null 2>&1; then
  HOMEBREW_NO_AUTO_UPDATE=1 brew install cocoapods
fi
pod --version

# Install Flutter artifacts for iOS.
flutter precache --ios

# Install Flutter dependencies (creates ios/Flutter/Generated.xcconfig).
flutter pub get

# Prepare iOS plugin registrant for Release (excludes unused/dev plugins).
flutter build ios --release --no-codesign --config-only

# Install CocoaPods dependencies.
cd ios
pod install

exit 0
