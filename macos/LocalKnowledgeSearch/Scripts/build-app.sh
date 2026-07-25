#!/bin/zsh

set -euo pipefail

script_directory="${0:A:h}"
project_directory="${script_directory:h}"
configuration="${CONFIGURATION:-release}"
default_output_directory="${HOME}/Library/Application Support/LocalKnowledgeSearch/Builds"
output_directory="${LOCAL_KNOWLEDGE_APP_OUTPUT_DIR:-${default_output_directory}}"
app_directory="${output_directory}/LocalKnowledgeSearch.app"
contents_directory="${app_directory}/Contents"

cd "${project_directory}"
swift build --configuration "${configuration}" --product LocalKnowledgeSearch
binary_directory="$(swift build --configuration "${configuration}" --show-bin-path)"

mkdir -p "${output_directory}"
rm -rf "${app_directory}"
mkdir -p "${contents_directory}/MacOS"
cp "${binary_directory}/LocalKnowledgeSearch" \
  "${contents_directory}/MacOS/LocalKnowledgeSearch"
cp "${project_directory}/Resources/Info.plist" "${contents_directory}/Info.plist"

# iCloud may attach Finder metadata to files under Documents while this script is
# running. That metadata is not app content and makes strict signature checks fail.
xattr -cr "${app_directory}"
codesign --force \
  --sign "${CODESIGN_IDENTITY:--}" \
  --identifier "com.localknowledge.LocalKnowledgeSearch" \
  "${app_directory}"
xattr -cr "${app_directory}"

echo "${app_directory}"
