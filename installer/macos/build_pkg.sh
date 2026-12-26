#!/usr/bin/env bash
# macOS (ARM64) 5 步原生向导 .pkg 安装包构建脚本（PRD/TDD v2.1 第 11.1 节）
# 需在 Apple Silicon Mac 或 GitHub Actions macos-14 runner 上运行。
set -euo pipefail

VERSION="${1:-1.1.0}"
ROOT_DIR="$(cd "$(dirname "$0")/../.." && pwd)"
APP_BUNDLE="${ROOT_DIR}/src-tauri/target/aarch64-apple-darwin/release/bundle/macos/SpellCheckerApp.app"
OUT_DIR="${ROOT_DIR}/dist"
STAGE_DIR="$(mktemp -d)"
trap 'rm -rf "$STAGE_DIR"' EXIT

mkdir -p "$OUT_DIR"

# 1. 注入三地 InfoPlist.strings 本地化显示名
if [[ -d "${APP_BUNDLE}/Contents/Resources" ]]; then
  cp -R "${ROOT_DIR}/src-tauri/InfoPlist/"*.lproj "${APP_BUNDLE}/Contents/Resources/"
fi

# 2. 生成组件包
COMPONENT_PKG="${STAGE_DIR}/SpellCheckerApp_component.pkg"
pkgbuild \
  --root "${APP_BUNDLE}" \
  --identifier "com.cineloom365.offline-proofreader" \
  --version "${VERSION}" \
  --install-location "/Applications/SpellCheckerApp.app" \
  "${COMPONENT_PKG}"

# 3. 编写 5 步安装向导 distribution.xml
DIST_XML="${STAGE_DIR}/distribution.xml"
cat > "${DIST_XML}" <<EOF
<?xml version="1.0" encoding="utf-8"?>
<installer-gui-script minSpecVersion="2">
  <title>简校·离线版</title>
  <readme file="macos_readme.html" mime-type="text/html"/>
  <license file="eula_zh.rtf" mime-type="text/rtf"/>
  <pkg-ref id="com.cineloom365.offline-proofreader"/>
  <options customize="never" require-scripts="false" hostArchitectures="arm64"/>
  <choices-outline>
    <line choice="default">
      <line choice="com.cineloom365.offline-proofreader"/>
    </line>
  </choices-outline>
  <choice id="default"/>
  <choice id="com.cineloom365.offline-proofreader" visible="false">
    <pkg-ref id="com.cineloom365.offline-proofreader"/>
  </choice>
  <pkg-ref id="com.cineloom365.offline-proofreader" version="${VERSION}">SpellCheckerApp_component.pkg</pkg-ref>
</installer-gui-script>
EOF

FINAL_PKG="${OUT_DIR}/SpellChecker_${VERSION}_aarch64.pkg"
productbuild \
  --distribution "${DIST_XML}" \
  --resources "${ROOT_DIR}/installer/docs" \
  --package-path "${STAGE_DIR}" \
  "${FINAL_PKG}"

echo "[打包完成] ${FINAL_PKG}"
shasum -a 256 "${FINAL_PKG}"
echo "提示：未公证版本首次打开请在 Finder 右键点击应用 -> 打开，或执行: xattr -cr /Applications/SpellCheckerApp.app"
